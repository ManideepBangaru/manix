"""Build the per-user supervisor graph (v1.5 — Router-Plan-Dispatch + typed inter-stage).

Replaces the v1.0 ReAct ``create_agent`` supervisor with an explicit
``StateGraph`` that:

  1. **router**   — classifies the user turn (chitchat | delegate) and
                    plans the stages of subagent fan-out via structured output.
                    Each task may carry ``depends_on_stages`` to reference an
                    earlier stage's actual output (v1.5).
  2. **chitchat** — answers small talk / meta questions directly. Terminal.
  3. **stage_runner** — fans out the current stage as parallel ``Send``s to
                        ``run_subagent``. Before constructing each ``Send``,
                        ``fan_out`` splices upstream stages' outputs into the
                        dispatched task body for every ``depends_on_stages``
                        reference (server-side inlining — v1.5).
  4. **run_subagent** — invokes one subagent under an isolated
                        ``checkpoint_ns`` (see ``subagent_dispatch``). Its
                        internal ``messages`` channel never lands in the
                        supervisor's ``messages`` (this is what kills the
                        duplicate-user-turn bubble in the UI). Also writes
                        ``{stage: [{agent_name, call_id, content}]}`` into
                        ``stage_outputs`` for downstream stages to splice.
  5. **collect_stage** — after all parallel subagents in the stage land,
                         either loops back to ``stage_runner`` (more stages)
                         or proceeds to ``emit_final``.
  6. **emit_final** — non-LLM. Appends one ``AIMessage`` to ``state.messages``,
                      verbatim from the subagent(s). Single subagent ⇒ its
                      content unchanged. Multiple ⇒ ``## <name>`` sections,
                      no paraphrasing. This is what enforces "no re-polish".

Memoised per ``(user_id, supervisor_settings.updated_at)`` with a short TTL.
Editing supervisor settings or any agent config invalidates the cache.
"""

from __future__ import annotations

import asyncio
import operator
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, TypedDict

from langchain.chat_models import init_chat_model
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    BaseMessageChunk,
    HumanMessage,
    SystemMessage,
)
from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Send
from sqlalchemy import text

from harness.checkpoint import get_checkpointer
from harness.config import get_settings
from harness.db import connection
from harness.logging_setup import get_logger
from harness.memory_client import get_user_profile_block, trigger_extract
from harness.prompt_templates import (
    CHITCHAT_TEMPLATE,
    ROUTER_TEMPLATE,
    load_prompt_templates,
)
from harness.router_prompt import (
    PlanLLM,
    build_router_system_prompt,
)
from harness.subagent_dispatch import invoke_subagent
from harness.subagent_factory import SubagentBuild, build_subagent

log = get_logger(__name__)

_TTL_SECONDS = 60
_SUBAGENT_TIMEOUT_SECONDS = 180.0


# ---------------------------------------------------------------------------
# Graph state
# ---------------------------------------------------------------------------


def _reset_or_extend(
    left: list[dict[str, Any]] | None,
    right: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Reducer for per-turn list channels with explicit reset.

    Semantics:
      * ``right is None``  → reset to ``[]``. Used by ``router_node`` at the
        start of every supervisor turn to clear the prior turn's working state.
      * ``right`` is a list → concat ``(left or []) + right``.

    Why this exists: ``operator.add`` makes the channel cumulative across the
    whole thread's checkpoint history. That's correct for ``messages`` but
    wrong for per-turn working state like ``stage_results`` — without a reset
    path, turn 2 would see turn 1's results still in the list, and
    ``emit_final`` would render both as `## <agent>` sections in the same
    AIMessage. ``None`` as the reset signal pairs cleanly with the
    ``| None`` annotation; no sentinel object needed.
    """
    if right is None:
        return []
    return [*(left or []), *right]


def _merge_stage_outputs(
    left: dict[int, list[dict[str, Any]]] | None,
    right: dict[int, list[dict[str, Any]]] | None,
) -> dict[int, list[dict[str, Any]]]:
    """Reducer for ``stage_outputs`` with explicit per-turn reset.

    Each ``run_subagent`` Send returns ``{stage_idx: [single_result]}``.
    LangGraph applies this reducer over all returns; the dict-merge with list
    concat keeps every parallel subagent's output addressable by stage index,
    in completion order. Order within a stage isn't used for splicing (the
    downstream task sees `### <agent>` sections), so non-determinism here is
    OK — same model as ``emit_final``.

    Reset semantics mirror ``_reset_or_extend``: ``right is None`` → return
    ``{}``. ``router_node`` returns ``None`` at the start of every turn so
    stage outputs from a prior turn don't leak into ``fan_out``'s dependency
    splicing.
    """
    if right is None:
        return {}
    out: dict[int, list[dict[str, Any]]] = dict(left or {})
    for k, v in right.items():
        out[k] = [*(out.get(k, [])), *v]
    return out


class _SupervisorState(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    plan: dict[str, Any] | None
    stage_index: int
    # ``stage_results`` and ``stage_outputs`` are per-turn working state. The
    # custom reducers treat a ``None`` return-value as "reset to empty"; every
    # other turn-scoped scratch channel added in the future should follow this
    # pattern instead of ``operator.add`` (which has no reset path).
    stage_results: Annotated[list[dict[str, Any]] | None, _reset_or_extend]
    stage_outputs: Annotated[
        dict[int, list[dict[str, Any]]] | None, _merge_stage_outputs
    ]
    # ``activity_log`` stays cumulative on purpose: the frontend reducer
    # partitions on ``router_decided`` boundaries so prior turns' panels
    # survive page reload and time-travel.
    activity_log: Annotated[list[dict[str, Any]], operator.add]


_DEP_SPLICE_CAP = 8000  # bytes per referenced stage, mirrors v1.2 transcript cap


def _splice_dependencies(
    task_text: str,
    deps: list[int],
    completed: dict[int, list[dict[str, Any]]],
) -> str:
    """Append upstream-stage outputs to a task body for server-side inlining.

    Each referenced stage appears as a ``Context from stage N:`` block; each
    subagent in that stage appears under a ``### <agent_name>`` heading.
    Empty stages render a placeholder so the downstream task can react to
    "no output" rather than silently miss the dependency.
    """
    parts: list[str] = [task_text]
    for d in deps:
        entries = completed.get(d) or []
        if not entries:
            parts.append(f"\n\nContext from stage {d}:\n(stage {d} produced no output)")
            continue
        sections: list[str] = []
        for r in entries:
            agent = r.get("agent_name") or "agent"
            content = r.get("content") or ""
            if len(content) > _DEP_SPLICE_CAP:
                content = content[:_DEP_SPLICE_CAP] + "\n[truncated]"
            sections.append(f"### {agent}\n{content}")
        parts.append(f"\n\nContext from stage {d}:\n" + "\n\n".join(sections))
    return "".join(parts)


def _now() -> str:
    return datetime.now(UTC).isoformat()


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------


@dataclass
class _CacheEntry:
    graph: Any
    settings_stamp: str
    expires_at: float


_cache: dict[str, _CacheEntry] = {}


# Step 6 / ADR-0006: fire-and-forget post-turn extract tasks. We hold
# strong references so the asyncio runtime doesn't drop a Task before it
# finishes; each task removes itself from the set in its done callback.
# The extractor's own per-thread rate-limit guard prevents a fast follow-up
# turn from stacking duplicate extractions.
_extract_tasks: set[asyncio.Task[dict[str, Any]]] = set()


def _trailing_transcript_for_extract(
    messages: list[BaseMessage],
    *,
    max_messages: int = 20,
) -> list[dict[str, Any]]:
    """Build the transcript slice the extractor sees.

    Filters to user + assistant turns only — system messages and tool
    messages carry no user assertions worth extracting. Caps at
    ``max_messages`` so we don't send a huge transcript to the LLM every
    turn; the extractor's cursor logic only acts on the slice after its
    last high-water mark anyway, so capping the input is fine.
    """
    slice_msgs: list[dict[str, Any]] = []
    for m in messages[-max_messages:]:
        m_type = getattr(m, "type", None)
        # LangChain's BaseMessage `.type` is "human", "ai", "system",
        # "tool". We map to the extractor's role enum.
        if m_type == "human":
            role = "user"
        elif m_type == "ai":
            role = "assistant"
        else:
            continue
        content_raw = getattr(m, "content", "")
        if isinstance(content_raw, list):
            # Anthropic-style multimodal content blocks. Join their text.
            parts: list[str] = []
            for block in content_raw:
                if isinstance(block, dict):
                    text_val = block.get("text")
                    if isinstance(text_val, str):
                        parts.append(text_val)
            content = "".join(parts)
        else:
            content = str(content_raw or "")
        if not content.strip():
            continue
        mid = getattr(m, "id", None) or f"msg-{uuid.uuid4().hex}"
        slice_msgs.append({"id": mid, "role": role, "content": content})
    return slice_msgs


def _schedule_post_turn_extract(
    *,
    user_id: str,
    thread_id: str,
    messages: list[BaseMessage],
) -> None:
    """Fire-and-forget the extractor at the tail of a supervisor turn.

    Called from chitchat_node and emit_final_node before they return. The
    actual MCP round-trip happens concurrently with the graph's transition
    to END, so the user-perceived latency is unchanged. The extractor's
    rate-limit guard (30s per thread) prevents back-to-back turns from
    stacking calls; cache invalidation on success happens inside
    ``trigger_extract``.
    """
    if not thread_id:
        return
    transcript = _trailing_transcript_for_extract(messages)
    if not transcript:
        return
    task = asyncio.create_task(
        trigger_extract(
            user_id=user_id,
            thread_id=thread_id,
            transcript=transcript,
        )
    )
    _extract_tasks.add(task)
    task.add_done_callback(_extract_tasks.discard)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


async def build_supervisor(user_id: str | None = None) -> Any:
    """Return a compiled supervisor graph for ``user_id`` (default: solo owner)."""
    user_id = user_id or get_settings().owner_id

    settings = await _load_supervisor_settings(user_id)
    prompt_templates = await load_prompt_templates()
    stamp = settings["updated_at"].isoformat()

    cached = _cache.get(user_id)
    now = time.time()
    if cached and cached.settings_stamp == stamp and cached.expires_at > now:
        return cached.graph

    agent_ids = await _list_visible_agents(user_id)
    builds: list[SubagentBuild] = list(
        await asyncio.gather(*(build_subagent(aid) for aid in agent_ids))
    )
    registry: dict[str, SubagentBuild] = {b.name: b for b in builds}

    log.info(
        "supervisor.build",
        user_id=user_id,
        model=settings["supervisor_model"],
        subagents=[b.name for b in builds],
    )

    model = init_chat_model(
        model=settings["supervisor_model"],
        model_provider=_provider_for(settings["supervisor_model"]),
    )
    router_model = model.with_structured_output(PlanLLM)
    checkpointer = await get_checkpointer()

    router_system = build_router_system_prompt(
        template=prompt_templates[ROUTER_TEMPLATE].content,
        routing_prompt_extra=settings["routing_prompt"] or "",
        registry=[(b.name, b.description, b.routing_profile) for b in builds],
    )

    # -----------------------------------------------------------------------
    # Nodes (closures over registry + models)
    # -----------------------------------------------------------------------

    async def router_node(state: _SupervisorState) -> dict[str, Any]:
        history = state.get("messages") or []
        # Pass the trailing window only — router does not need full history.
        trailing = [m for m in history if not isinstance(m, SystemMessage)][-6:]
        plan_llm: PlanLLM = await router_model.ainvoke(
            [SystemMessage(content=router_system), *trailing]
        )

        # Validate agent names; fall back to chitchat if any are unknown.
        fell_back = False
        fallback_reason = ""
        if plan_llm.mode == "delegate":
            unknown: list[str] = []
            for stage in plan_llm.stages:
                for t in stage:
                    if t.agent_name not in registry:
                        unknown.append(t.agent_name)
            if unknown or not plan_llm.stages:
                log.warning(
                    "router.unknown_agents_or_empty",
                    unknown=unknown,
                    stages=len(plan_llm.stages),
                )
                fell_back = True
                fallback_reason = (
                    f"router fell back to chitchat (unknown agents: {unknown})"
                    if unknown
                    else "router fell back to chitchat (empty plan)"
                )

        if fell_back:
            plan_dict: dict[str, Any] = {
                "mode": "chitchat",
                "stages": [],
                "rationale": plan_llm.rationale or fallback_reason,
            }
        else:
            # Seal deterministic call_ids into the plan so HITL resume reuses
            # the same checkpoint_ns and the subagent picks up from its
            # checkpoint.
            stages_with_ids = [
                [
                    {
                        "agent_name": t.agent_name,
                        "task": t.task,
                        "call_id": uuid.uuid4().hex,
                        "depends_on_stages": list(t.depends_on_stages or []),
                    }
                    for t in stage
                ]
                for stage in plan_llm.stages
            ]
            plan_dict = {
                "mode": plan_llm.mode,
                "stages": stages_with_ids,
                "rationale": plan_llm.rationale,
            }

        log.info(
            "router.plan",
            mode=plan_dict["mode"],
            stage_count=len(plan_dict["stages"]),
            task_count=sum(len(s) for s in plan_dict["stages"]),
            rationale=plan_dict["rationale"],
        )

        activity_evt: dict[str, Any] = {
            "kind": "router_decided",
            "ts": _now(),
            "mode": plan_dict["mode"],
            "rationale": plan_dict["rationale"],
            "stages": plan_dict["stages"],
        }
        # ``None`` for ``stage_results`` / ``stage_outputs`` is the explicit
        # reset signal handled by ``_reset_or_extend`` and
        # ``_merge_stage_outputs``. Without it, those channels carry the
        # PRIOR turn's working state into this turn (``operator.add`` has no
        # reset path), and ``emit_final`` would mash both turns' subagent
        # outputs into one AIMessage. ``activity_log`` stays cumulative on
        # purpose so the frontend reducer can rehydrate prior turns' panels
        # on cold-load / time-travel.
        return {
            "plan": plan_dict,
            "stage_index": 0,
            "stage_results": None,
            "stage_outputs": None,
            "activity_log": [activity_evt],
        }

    async def chitchat_node(state: _SupervisorState) -> dict[str, Any]:
        history = state.get("messages") or []
        trailing = [m for m in history if not isinstance(m, SystemMessage)][-8:]
        # Step 4 pre-model hook: fetch the user's global semantic facts from
        # the standalone memory MCP server (ADR-0001) and prepend them to
        # the chitchat system prompt. This is what makes
        # "what do you know about me?" answer from real memory rather than
        # the conversation transcript alone. Failure is silent — the helper
        # returns ``""`` if the memory server is unreachable; chitchat then
        # behaves exactly as it did pre-Step-4.
        profile_block = await get_user_profile_block(user_id)
        system_content = (
            f"{profile_block}\n{prompt_templates[CHITCHAT_TEMPLATE].content}"
            if profile_block
            else prompt_templates[CHITCHAT_TEMPLATE].content
        )
        # Stream the reply via ``astream`` so the frontend receives per-chunk
        # ``AIMessageChunk`` deltas through LangGraph's ``messages`` stream
        # mode. We aggregate the chunks (chunk + chunk yields a chunk whose
        # ``id`` is preserved from the first), then return one ``AIMessage``
        # whose id matches what the client already assembled — so the SDK
        # reconciles the streamed in-progress message with the canonical
        # state message cleanly instead of treating them as two messages.
        aggregated: BaseMessageChunk | None = None
        stream_iter: Any = model.astream(
            [SystemMessage(content=system_content), *trailing]
        )
        async for chunk in stream_iter:
            piece: BaseMessageChunk = chunk
            aggregated = piece if aggregated is None else aggregated + piece
        if aggregated is not None:
            content_raw: Any = aggregated.content
            if isinstance(content_raw, str):
                content: str = content_raw
            elif isinstance(content_raw, list):
                parts: list[str] = []
                for block in content_raw:
                    if isinstance(block, dict):
                        text_val: Any = block.get("text")
                        if isinstance(text_val, str):
                            parts.append(text_val)
                    elif isinstance(block, str):
                        parts.append(block)
                content = "".join(parts)
            else:
                content = str(content_raw) if content_raw is not None else ""
            msg_id: str = aggregated.id or f"sup-chitchat-{uuid.uuid4().hex}"
        else:
            content = ""
            msg_id = f"sup-chitchat-{uuid.uuid4().hex}"
        ai = AIMessage(
            id=msg_id,
            content=content,
            additional_kwargs={"source": "supervisor_chitchat"},
        )
        # Step 6 / ADR-0006: schedule post-turn fact extraction. The new
        # AIMessage isn't in `state['messages']` yet (we're about to
        # return it), but the extractor only learns from USER turns —
        # which are already present — so the trailing snapshot we hand it
        # is accurate. Fire-and-forget; never affects user-visible latency.
        try:
            from langgraph.config import get_config

            cfg = get_config() or {}
            thread_id = (cfg.get("configurable") or {}).get("thread_id") or ""
        except Exception:  # pragma: no cover - only when called outside graph
            thread_id = ""
        _schedule_post_turn_extract(
            user_id=user_id,
            thread_id=str(thread_id),
            messages=list(history),
        )
        return {
            "messages": [ai],
            "activity_log": [
                {
                    "kind": "chitchat_replied",
                    "ts": _now(),
                    "message_id": msg_id,
                    "mode": "chitchat",
                }
            ],
        }

    def stage_runner_node(state: _SupervisorState) -> dict[str, Any]:
        # Pure routing node — emits Sends via conditional edge below. Records
        # the stage-started marker so the UI can show "Stage N · running"
        # as soon as the supervisor enters it.
        idx = state.get("stage_index", 0)
        return {
            "activity_log": [
                {"kind": "stage_started", "ts": _now(), "stage_index": idx}
            ]
        }

    def fan_out(state: _SupervisorState) -> list[Send]:
        plan = state.get("plan") or {}
        idx = state.get("stage_index", 0)
        stages = plan.get("stages", [])
        if idx >= len(stages):
            # No more stages — collect_stage will route to emit_final.
            return [Send("collect_stage", {})]
        stage = stages[idx]

        # ``stage_outputs`` accumulates across turns (PostgresSaver-backed channel).
        # Filter to only entries whose call_id belongs to the CURRENT plan, so a
        # stage-1 task in turn 2 doesn't read a stage-0 entry left over from turn 1.
        current_call_ids: dict[int, set[str]] = {}
        for s_idx, s in enumerate(stages):
            current_call_ids[s_idx] = {t["call_id"] for t in s if "call_id" in t}
        raw_outputs = state.get("stage_outputs") or {}
        completed_outputs: dict[int, list[dict[str, Any]]] = {}
        for s_idx, entries in raw_outputs.items():
            wanted = current_call_ids.get(s_idx, set())
            kept = [e for e in entries if e.get("call_id") in wanted]
            if kept:
                completed_outputs[s_idx] = kept

        sends: list[Send] = []
        for t in stage:
            requested_deps = t.get("depends_on_stages") or []
            valid_deps = [
                d for d in requested_deps if isinstance(d, int) and 0 <= d < idx
            ]
            if len(valid_deps) != len(requested_deps):
                log.warning(
                    "router.depends_on_clamped",
                    agent=t.get("agent_name"),
                    requested=requested_deps,
                    kept=valid_deps,
                    current_stage=idx,
                )
            task_text = t.get("task", "")
            if valid_deps:
                task_text = _splice_dependencies(task_text, valid_deps, completed_outputs)
            dispatched_spec = {**t, "task": task_text}
            sends.append(
                Send(
                    "run_subagent",
                    {
                        "_task_spec": dispatched_spec,
                        "_stage": idx,
                    },
                )
            )
        return sends

    async def run_subagent_node(payload: dict[str, Any]) -> dict[str, Any]:
        spec = payload["_task_spec"]
        stage_idx: int = payload["_stage"]
        agent_name: str = spec["agent_name"]
        task: str = spec["task"]
        call_id: str = spec["call_id"]

        build = registry.get(agent_name)
        started_evt = {
            "kind": "subagent_started",
            "ts": _now(),
            "stage": stage_idx,
            "call_id": call_id,
            "agent_name": agent_name,
            "agent_id": build.id if build else "",
            "task": task,
        }

        if build is None:
            # Should never happen — router validates — but stay defensive.
            log.error("subagent.missing_at_dispatch", agent=agent_name)
            placeholder = f"(specialist '{agent_name}' is unavailable)"
            finished_evt = {
                "kind": "subagent_finished",
                "ts": _now(),
                "stage": stage_idx,
                "call_id": call_id,
                "agent_name": agent_name,
                "agent_id": "",
                "content": placeholder,
                "transcript": [],
                "transcript_truncated": False,
                "duration_ms": 0,
            }
            return {
                "stage_results": [
                    {
                        "agent_name": agent_name,
                        "agent_id": "",
                        "content": placeholder,
                        "call_id": call_id,
                        "stage": stage_idx,
                    }
                ],
                "stage_outputs": {
                    stage_idx: [
                        {
                            "agent_name": agent_name,
                            "call_id": call_id,
                            "content": placeholder,
                        }
                    ]
                },
                "activity_log": [started_evt, finished_evt],
            }

        from langgraph.config import get_config

        parent_cfg: RunnableConfig = get_config() or {}  # type: ignore[assignment]

        # Emit `subagent_started` to the live custom-event channel BEFORE
        # invoking the subagent. The activity_log entry (returned at node
        # exit) is the durable source of truth for cold load / time travel,
        # but it only flushes when the node returns — which is *after* the
        # subagent finishes. Without this live signal, the frontend reducer
        # has no row to attach `subagent_tool_call` events to during the run,
        # so tool chips would only appear post hoc via the
        # subagent_finished.transcript backfill.
        try:
            from langgraph.config import get_stream_writer

            writer = get_stream_writer()
            if writer is not None:
                writer(started_evt)
        except Exception:  # pragma: no cover - not inside a streaming context
            pass

        t0 = time.monotonic()
        try:
            async with asyncio.timeout(_SUBAGENT_TIMEOUT_SECONDS):
                result = await invoke_subagent(
                    build=build, task=task, parent_cfg=parent_cfg, call_id=call_id
                )
        except GraphInterrupt:
            # HITL interrupts are control flow, not failures. Let LangGraph
            # bubble them through the supervisor so the frontend can resume.
            raise
        except TimeoutError:
            message = (
                f"(specialist '{agent_name}' timed out after "
                f"{int(_SUBAGENT_TIMEOUT_SECONDS)} seconds)"
            )
            result = {
                "agent_name": agent_name,
                "agent_id": build.id,
                "content": message,
                "call_id": call_id,
                "transcript": [],
                "transcript_truncated": False,
                "status": "timeout",
                "error": message,
            }
        except Exception as exc:  # pragma: no cover - provider/network dependent
            message = f"(specialist '{agent_name}' failed: {exc})"
            log.exception("subagent.dispatch_failed", agent=agent_name, error=str(exc))
            result = {
                "agent_name": agent_name,
                "agent_id": build.id,
                "content": message,
                "call_id": call_id,
                "transcript": [],
                "transcript_truncated": False,
                "status": "error",
                "error": str(exc),
            }
        duration_ms = int((time.monotonic() - t0) * 1000)
        result["stage"] = stage_idx

        finished_evt = {
            "kind": "subagent_finished",
            "ts": _now(),
            "stage": stage_idx,
            "call_id": call_id,
            "agent_name": result["agent_name"],
            "agent_id": result.get("agent_id", ""),
            "content": result["content"],
            "status": result.get("status", "completed"),
            "transcript": result.get("transcript", []),
            "transcript_truncated": bool(result.get("transcript_truncated")),
            "duration_ms": duration_ms,
        }
        return {
            "stage_results": [result],
            "stage_outputs": {
                stage_idx: [
                    {
                        "agent_name": result["agent_name"],
                        "call_id": call_id,
                        "content": result["content"],
                        "status": result.get("status", "completed"),
                    }
                ]
            },
            "activity_log": [started_evt, finished_evt],
        }

    def collect_stage_node(state: _SupervisorState) -> dict[str, Any]:
        # Bump the stage index. Routing decision is made by the conditional edge.
        idx = state.get("stage_index", 0)
        return {
            "stage_index": idx + 1,
            "activity_log": [
                {"kind": "stage_finished", "ts": _now(), "stage_index": idx}
            ],
        }

    def collect_router(state: _SupervisorState) -> str:
        plan = state.get("plan") or {}
        stages = plan.get("stages", [])
        idx = state.get("stage_index", 0)
        if idx < len(stages):
            return "stage_runner"
        return "emit_final"

    async def emit_final_node(state: _SupervisorState) -> dict[str, Any]:
        results = list(state.get("stage_results") or [])
        # Order by (stage, call dispatch order). Sends within a stage land in
        # whatever order they complete; sort by stage then by original index
        # in the plan to keep output deterministic.
        plan = state.get("plan") or {}
        order_key: dict[str, tuple[int, int]] = {}
        for s_idx, stage in enumerate(plan.get("stages", [])):
            for t_idx, t in enumerate(stage):
                order_key[t["call_id"]] = (s_idx, t_idx)
        results.sort(key=lambda r: order_key.get(r["call_id"], (r.get("stage", 0), 0)))

        # Step 6 / ADR-0006: kick off the post-turn extractor exactly once
        # at the top of emit_final, regardless of which return branch we
        # take. The extractor learns from USER messages, which are already
        # in state['messages']; we don't need the still-being-built
        # AIMessage in scope.
        try:
            from langgraph.config import get_config

            cfg = get_config() or {}
            thread_id = (cfg.get("configurable") or {}).get("thread_id") or ""
        except Exception:  # pragma: no cover - only when called outside graph
            thread_id = ""
        _schedule_post_turn_extract(
            user_id=user_id,
            thread_id=str(thread_id),
            messages=list(state.get("messages") or []),
        )

        msg_id = f"sup-final-{uuid.uuid4().hex}"
        if not results:
            ai = AIMessage(
                id=msg_id,
                content="(no specialist produced a response)",
                additional_kwargs={"source": "supervisor_empty"},
            )
            return {
                "messages": [ai],
                "activity_log": [
                    {
                        "kind": "final_emitted",
                        "ts": _now(),
                        "message_id": msg_id,
                        "mode": "delegate",
                        "source_agents": [],
                    }
                ],
            }
        if len(results) == 1:
            r = results[0]
            ai = AIMessage(
                id=msg_id,
                content=r["content"],
                additional_kwargs={
                    "source": "subagent_passthrough",
                    "source_agent": r["agent_name"],
                    "source_agent_id": r.get("agent_id"),
                },
            )
            return {
                "messages": [ai],
                "activity_log": [
                    {
                        "kind": "final_emitted",
                        "ts": _now(),
                        "message_id": msg_id,
                        "mode": "delegate",
                        "source_agents": [r["agent_name"]],
                    }
                ],
            }
        sections = [f"## {r['agent_name']}\n{r['content']}" for r in results]
        source_agents = [r["agent_name"] for r in results]
        ai = AIMessage(
            id=msg_id,
            content="\n\n".join(sections),
            additional_kwargs={
                "source": "subagent_passthrough_multi",
                "source_agents": source_agents,
            },
        )
        return {
            "messages": [ai],
            "activity_log": [
                {
                    "kind": "final_emitted",
                    "ts": _now(),
                    "message_id": msg_id,
                    "mode": "delegate",
                    "source_agents": source_agents,
                }
            ],
        }

    # -----------------------------------------------------------------------
    # Assemble graph
    # -----------------------------------------------------------------------

    g: StateGraph = StateGraph(_SupervisorState)
    g.add_node("router", router_node)
    g.add_node("chitchat", chitchat_node)
    g.add_node("stage_runner", stage_runner_node)
    g.add_node("run_subagent", run_subagent_node)
    g.add_node("collect_stage", collect_stage_node)
    g.add_node("emit_final", emit_final_node)

    g.add_edge(START, "router")
    g.add_conditional_edges(
        "router",
        lambda s: (
            "chitchat" if (s.get("plan") or {}).get("mode") == "chitchat" else "stage_runner"
        ),
        {"chitchat": "chitchat", "stage_runner": "stage_runner"},
    )
    g.add_conditional_edges(
        "stage_runner",
        fan_out,
        ["run_subagent", "collect_stage"],
    )
    g.add_edge("run_subagent", "collect_stage")
    g.add_conditional_edges(
        "collect_stage",
        collect_router,
        {"stage_runner": "stage_runner", "emit_final": "emit_final"},
    )
    g.add_edge("chitchat", END)
    g.add_edge("emit_final", END)

    compiled = g.compile(checkpointer=checkpointer)

    # Static LangSmith tags + metadata for the supervisor's outer trace. The
    # supervisor's project is set via the ``LANGSMITH_PROJECT`` env var.
    # Subagent invocations override the project per-call inside
    # ``invoke_subagent``.
    compiled = compiled.with_config(
        tags=[
            "supervisor",
            "supervisor:v1.5",
            f"owner:{user_id}",
            f"model:{settings['supervisor_model']}",
        ],
        metadata={
            "is_supervisor": True,
            "supervisor_version": "1.5",
            "owner_id": user_id,
            "supervisor_model": settings["supervisor_model"],
        },
    )

    _cache[user_id] = _CacheEntry(
        graph=compiled, settings_stamp=stamp, expires_at=now + _TTL_SECONDS
    )
    return compiled


async def preview_routing(
    user_id: str, message: str, preview_agent_id: str | None = None
) -> dict[str, Any]:
    """Run the structured router without dispatching workers or tools."""
    settings = await _load_supervisor_settings(user_id)
    prompt_templates = await load_prompt_templates()
    async with connection() as conn:
        rows = list(
            await conn.execute(
                text(
                    "SELECT id::text AS id, name, description, routing_profile "
                    "FROM agent_configs "
                    "WHERE subagent_enabled = TRUE AND publication_state = 'published' "
                    "AND (owner_id = :u OR id IN ("
                    "SELECT agent_id FROM subscriptions "
                    "WHERE user_id = :u AND ended_at IS NULL) "
                    "OR visibility = 'public') ORDER BY name"
                ),
                {"u": user_id},
            )
        ).mappings().all()
        if preview_agent_id and not any(r["id"] == preview_agent_id for r in rows):
            draft = (
                await conn.execute(
                    text(
                        "SELECT id::text AS id, name, description, routing_profile "
                        "FROM agent_configs WHERE id = :id AND owner_id = :u"
                    ),
                    {"id": preview_agent_id, "u": user_id},
                )
            ).mappings().first()
            if draft is not None:
                rows.append(draft)
    registry = [
        (r["name"], r["description"], dict(r["routing_profile"] or {}))
        for r in rows
    ]
    router_system = build_router_system_prompt(
        template=prompt_templates[ROUTER_TEMPLATE].content,
        routing_prompt_extra=settings["routing_prompt"] or "",
        registry=registry,
    )
    model = init_chat_model(
        model=settings["supervisor_model"],
        model_provider=_provider_for(settings["supervisor_model"]),
    ).with_structured_output(PlanLLM)
    plan: PlanLLM = await model.ainvoke(
        [SystemMessage(content=router_system), HumanMessage(content=message)]
    )
    known = {r["name"] for r in rows}
    unknown = sorted(
        {
            task.agent_name
            for stage in plan.stages
            for task in stage
            if task.agent_name not in known
        }
    )
    return {
        "message": message,
        "plan": plan.model_dump(mode="json"),
        "published_agents": [
            {
                "name": name,
                "description": description,
                "routing_profile": profile,
            }
            for name, description, profile in registry
        ],
        "unknown_agents": unknown,
    }


def invalidate_supervisor(user_id: str | None = None) -> None:
    if user_id is None:
        _cache.clear()
    else:
        _cache.pop(user_id, None)


# ---------------------------------------------------------------------------
# LangGraph Server entry point — registered in langgraph.json
# ---------------------------------------------------------------------------


async def make_supervisor_graph() -> Any:
    """Factory referenced by ``langgraph.json``. Solo mode → owner from env."""
    return await build_supervisor()


# ---------------------------------------------------------------------------
# Internal
# ---------------------------------------------------------------------------


async def _load_supervisor_settings(user_id: str) -> dict[str, Any]:
    async with connection() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT supervisor_model, routing_prompt, updated_at "
                    "FROM user_supervisor_settings WHERE user_id = :u"
                ),
                {"u": user_id},
            )
        ).mappings().first()
    if row is None:
        raise LookupError(f"no user_supervisor_settings row for {user_id}")
    return dict(row)


async def _list_visible_agents(user_id: str) -> list[str]:
    """Owned + subscribed (active) + public — the multi-tenant query.

    In v1 only the first clause matches (`owner_id = 'me'`). The other
    clauses are present so flipping multi-user on requires no schema or
    query changes (CLAUDE.md "multi-tenancy posture").
    """
    sql = text(
        """
        SELECT id::text AS id FROM agent_configs
        WHERE subagent_enabled = TRUE AND publication_state = 'published' AND (
              owner_id = :u
           OR id IN (
                SELECT agent_id FROM subscriptions
                WHERE user_id = :u AND ended_at IS NULL
              )
           OR visibility = 'public'
        )
        ORDER BY name
        """
    )
    async with connection() as conn:
        rows = (await conn.execute(sql, {"u": user_id})).all()
    return [r[0] for r in rows]


def _provider_for(model_name: str) -> str:
    """Heuristic provider inference for the supervisor's model id.

    The default is Anthropic's claude-haiku — but we keep this open so the
    user's ``user_supervisor_settings.supervisor_model`` can point anywhere
    ``init_chat_model`` understands.
    """
    name = model_name.lower()
    if name.startswith("claude"):
        return "anthropic"
    if name.startswith(("gpt-", "o1", "o3", "o4")):
        return "openai"
    if name.startswith(("gemini", "google")):
        return "google_genai"
    if name.startswith(("ollama", "llama", "qwen", "mistral")):
        return "ollama"
    return "anthropic"


# Re-export legacy name so external callers (if any) keep importing.
__all__ = [
    "build_supervisor",
    "invalidate_supervisor",
    "make_supervisor_graph",
]
