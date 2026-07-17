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
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Annotated, Any, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, BaseMessageChunk, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Send
from sqlalchemy import text

from harness import model_registry
from harness.app_config import current_app_config
from harness.checkpoint import get_checkpointer
from harness.db import connection
from harness.logging_setup import get_logger
from harness.memory_client import get_user_profile_block, trigger_extract
from harness.model_registry import UnknownModelError
from harness.router_prompt import (
    CHITCHAT_SYSTEM_PROMPT,
    PlanLLM,
    build_router_system_prompt,
)
from harness.subagent_dispatch import invoke_subagent
from harness.subagent_factory import (
    SubagentBuild,
    build_subagent,
    build_with_model_override,
)

log = get_logger(__name__)

_TTL_SECONDS = 60


# ---------------------------------------------------------------------------
# Per-request overrides (chat-time model + forced-agent selection)
# ---------------------------------------------------------------------------


@dataclass
class _ModelCacheEntry:
    model: Any
    expires_at: float


# Chat-time override models, resolved at node time and memoised per
# (user_id, provider, model). A session-sticky chat override sends the same
# pair every message; memoising keeps us from rebuilding the chat model each
# turn. Entries expire with the same TTL as the graph cache. This is
# deliberately NOT folded into the per-user graph cache: overrides resolve at
# node time so the shared graph cache is never re-keyed / poisoned by a
# per-request choice.
_override_model_cache: dict[tuple[str, str, str], _ModelCacheEntry] = {}


def _read_overrides(cfg: RunnableConfig | None) -> tuple[str, str, str]:
    """Extract ``(override_provider, override_model, forced_agent)`` from config."""
    configurable = (cfg or {}).get("configurable") or {}
    return (
        str(configurable.get("override_provider") or ""),
        str(configurable.get("override_model") or ""),
        str(configurable.get("forced_agent") or ""),
    )


async def _resolve_override_model(user_id: str, provider: str, model: str) -> Any | None:
    """Build a chat model for a chat-time override, or ``None`` to fall back.

    Validates the ``(provider, model)`` pair against the enabled catalog by
    provider — never by model name alone (the same model string can exist under
    two rows, e.g. Ollama local vs cloud). On an unknown/disabled pair — an edge
    case, since the UI only offers enabled models — logs and returns ``None`` so
    the caller uses the default model rather than hard-failing the turn.
    Memoised per ``(user_id, provider, model)``.
    """
    if not provider or not model:
        return None
    key = (user_id, provider, model)
    now = time.time()
    cached = _override_model_cache.get(key)
    if cached and cached.expires_at > now:
        return cached.model
    if not await model_registry.is_enabled(user_id, provider, model):
        log.warning("supervisor.override_invalid", provider=provider, model=model)
        return None
    built = await model_registry.build_chat_model(user_id, provider, model)
    _override_model_cache[key] = _ModelCacheEntry(model=built, expires_at=now + _TTL_SECONDS)
    return built


def _latest_human_text(history: list[BaseMessage]) -> str:
    """Return the text content of the most recent human turn (or "")."""
    for m in reversed(history):
        if getattr(m, "type", None) == "human":
            content: Any = m.content
            return content if isinstance(content, str) else str(content)
    return ""


def _forced_plan(forced_agent: str, history: list[BaseMessage]) -> dict[str, Any]:
    """Synthesize a one-stage/one-task delegate plan for a user-forced agent.

    Mirrors the router LLM's plan shape (including a sealed ``call_id``) so the
    rest of the graph is agnostic to whether routing was forced from the
    composer or decided by the model. Using this bypasses the router LLM
    entirely — the user already made the routing decision.
    """
    return {
        "mode": "delegate",
        "stages": [
            [
                {
                    "agent_name": forced_agent,
                    "task": _latest_human_text(history),
                    "call_id": uuid.uuid4().hex,
                    "depends_on_stages": [],
                }
            ]
        ],
        "rationale": "forced by user selection",
    }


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
    user_id = user_id or current_app_config().owner_id

    settings = await _load_supervisor_settings(user_id)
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

    checkpointer = await get_checkpointer()

    # Provider + decrypted key come from the models catalog (ADR-0009); ollama
    # base_url is injected by build_chat_model. If the supervisor model isn't in
    # the enabled catalog the app isn't configured yet (empty-catalog first boot
    # is the default now). Return a terminal stub graph that tells the user to
    # add a model — this keeps the server BOOTING HEALTHY (the runtime may build
    # graphs eagerly at startup) so they can actually reach Settings. Adding a
    # model calls invalidate_supervisor, so the next request builds for real.
    try:
        model = await model_registry.build_model_for(user_id, settings["supervisor_model"])
    except UnknownModelError:
        log.warning(
            "supervisor.unconfigured",
            user_id=user_id,
            model=settings["supervisor_model"],
            hint="add a model in Settings → Models & keys",
        )
        graph = _build_unconfigured_graph(checkpointer)
        _cache[user_id] = _CacheEntry(graph=graph, settings_stamp=stamp, expires_at=now + _TTL_SECONDS)
        return graph
    router_model = model.with_structured_output(PlanLLM)

    router_system = build_router_system_prompt(
        routing_prompt_extra=settings["routing_prompt"] or "",
        registry=[(b.name, b.description) for b in builds],
    )

    # -----------------------------------------------------------------------
    # Nodes (closures over registry + models)
    # -----------------------------------------------------------------------

    async def router_node(state: _SupervisorState) -> dict[str, Any]:
        from langgraph.config import get_config

        history = state.get("messages") or []
        _ov_provider, _ov_model, forced_agent = _read_overrides(get_config())

        # Forced-agent branch: the user pinned a specific agent in the composer.
        # Skip the router LLM entirely and synthesize a one-stage/one-task plan
        # that dispatches exactly that agent with the latest user turn. A forced
        # agent that's no longer visible (disabled/renamed after page load)
        # falls through to normal LLM routing.
        if forced_agent and forced_agent in registry:
            plan_dict: dict[str, Any] = _forced_plan(forced_agent, history)
        else:
            if forced_agent:
                log.warning("router.forced_agent_missing", forced_agent=forced_agent)

            # Chat-time model override applies to the routing LLM in auto-route.
            override_model = await _resolve_override_model(user_id, _ov_provider, _ov_model)
            active_router = (
                override_model.with_structured_output(PlanLLM)
                if override_model is not None
                else router_model
            )

            # Pass the trailing window only — router does not need full history.
            trailing = [m for m in history if not isinstance(m, SystemMessage)][-6:]
            plan_llm: PlanLLM = await active_router.ainvoke(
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
                plan_dict = {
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
        from langgraph.config import get_config

        history = state.get("messages") or []
        trailing = [m for m in history if not isinstance(m, SystemMessage)][-8:]
        # Chat-time model override applies to the chitchat reply too.
        _ov_provider, _ov_model, _ = _read_overrides(get_config())
        override_model = await _resolve_override_model(user_id, _ov_provider, _ov_model)
        active_model = override_model if override_model is not None else model
        # Step 4 pre-model hook: fetch the user's global semantic facts from
        # the standalone memory MCP server (ADR-0001) and prepend them to
        # the chitchat system prompt. This is what makes
        # "what do you know about me?" answer from real memory rather than
        # the conversation transcript alone. Failure is silent — the helper
        # returns ``""`` if the memory server is unreachable; chitchat then
        # behaves exactly as it did pre-Step-4.
        profile_block = await get_user_profile_block(user_id)
        system_content = (
            f"{profile_block}\n{CHITCHAT_SYSTEM_PROMPT}"
            if profile_block
            else CHITCHAT_SYSTEM_PROMPT
        )
        # Stream the reply via ``astream`` so the frontend receives per-chunk
        # ``AIMessageChunk`` deltas through LangGraph's ``messages`` stream
        # mode. We aggregate the chunks (chunk + chunk yields a chunk whose
        # ``id`` is preserved from the first), then return one ``AIMessage``
        # whose id matches what the client already assembled — so the SDK
        # reconciles the streamed in-progress message with the canonical
        # state message cleanly instead of treating them as two messages.
        aggregated: BaseMessageChunk | None = None
        stream_iter: Any = active_model.astream(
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

        # Chat-time model override cascades into the executing subagent: rebuild
        # it on the picked (provider, model), preserving everything else about
        # the agent (HITL included). On an invalid pair the resolver returns
        # None and the agent runs on its own configured model.
        dispatch_build = build
        _ov_provider, _ov_model, _ = _read_overrides(parent_cfg)
        if await _resolve_override_model(user_id, _ov_provider, _ov_model) is not None:
            ov_graph = await build_with_model_override(build.id, _ov_provider, _ov_model)
            dispatch_build = replace(build, graph=ov_graph)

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
        result = await invoke_subagent(
            build=dispatch_build, task=task, parent_cfg=parent_cfg, call_id=call_id
        )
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


def invalidate_supervisor(user_id: str | None = None) -> None:
    if user_id is None:
        _cache.clear()
    else:
        _cache.pop(user_id, None)


# ---------------------------------------------------------------------------
# Unconfigured fallback (empty model catalog → first-run before Settings)
# ---------------------------------------------------------------------------

_UNCONFIGURED_MESSAGE = (
    "No usable model is configured yet. Open **Settings → Models & keys**, add a "
    "provider + model (paste the API key, click **Test**, then **Save**), set one "
    "as the default, and pick it as the supervisor model. Then start a new chat."
)


def _build_unconfigured_graph(checkpointer: Any) -> Any:
    """A terminal graph that only tells the user to configure a model.

    Used when the supervisor model isn't in the enabled catalog so the server
    still boots healthy (see build_supervisor). Compiled with the shared
    checkpointer so it behaves like any other thread.
    """

    async def _needs_config(_state: _SupervisorState) -> dict[str, Any]:
        return {"messages": [AIMessage(content=_UNCONFIGURED_MESSAGE)]}

    g: StateGraph = StateGraph(_SupervisorState)
    g.add_node("needs_config", _needs_config)
    g.add_edge(START, "needs_config")
    g.add_edge("needs_config", END)
    return g.compile(checkpointer=checkpointer)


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
        WHERE subagent_enabled = TRUE AND (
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


# Re-export legacy name so external callers (if any) keep importing.
__all__ = [
    "build_supervisor",
    "invalidate_supervisor",
    "make_supervisor_graph",
]
