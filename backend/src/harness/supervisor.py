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

import httpx
from langchain_core.messages import AIMessage, BaseMessage, BaseMessageChunk, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphBubbleUp
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Checkpointer, RetryPolicy, Send
from sqlalchemy import text

from harness import model_registry
from harness.app_config import current_app_config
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
from harness.subagent_factory import SubagentBuild, build_subagent

log = get_logger(__name__)

_TTL_SECONDS = 60

# Recall happens before the first token reaches the user, so it gets a tight
# deadline rather than the MCP default.
_MEMORY_RECALL_TIMEOUT_S = 3.0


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


# ---------------------------------------------------------------------------
# Guarded dispatch (fault isolation + deadline)
#
# Module-level rather than closed over inside `build_supervisor` so it is
# reachable from tests without a database or a provider key — the node itself
# is a closure and is not.
# ---------------------------------------------------------------------------

#: Wall-clock budget for ONE leg of a subagent dispatch. The timer restarts
#: after each HITL resume, so time the user spends thinking is correctly
#: excluded.
#:
#: ponytail: a constant. Move to an `app_settings` key (ADR-0010) if anyone
#: ever needs to tune it; it is deliberately NOT `model_params`, which is
#: splatted into `init_chat_model` and would break on a foreign key.
_SUBAGENT_TIMEOUT_S = 600.0

#: User-facing failure copy, by reason. Deliberately separate from the
#: technical `error` string: `content` is rendered verbatim into the chat
#: bubble, spliced into downstream stage tasks, and persisted forever, whereas
#: a provider's `APIStatusError.__str__` carries the raw response body.
_FAILURE_NOTES = {
    "timeout": "it timed out",
    "error": "an internal error occurred",
    "missing": "it is not available",
}


def _failure_result(
    agent_name: str, agent_id: str, call_id: str, *, reason: str, error: str
) -> dict[str, Any]:
    """A SubResult standing in for a dispatch that did not produce an answer."""
    return {
        "agent_name": agent_name,
        "agent_id": agent_id,
        "call_id": call_id,
        "content": (
            f"(specialist '{agent_name}' could not complete this task — "
            f"{_FAILURE_NOTES[reason]})"
        ),
        "transcript": [],
        "transcript_truncated": False,
        "error": error,  # panel + logs only; never reaches the chat bubble
    }


def _is_transient_provider_error(exc: Exception) -> bool:
    """Retry only what a retry can actually fix.

    Deliberately NOT langgraph's `default_retry_on`, which is an
    everything-except-a-blocklist predicate — it would happily retry a 400 or a
    401, turning one bad request into three and one wrong API key into three
    rejected calls.

    Retried: connection failures, 429, and 5xx. Not retried: 4xx (the request is
    wrong, not unlucky), `ValueError` including pydantic validation,
    `UnknownModelError` (a `LookupError` — the catalog says no), `TimeoutError`,
    and `GraphBubbleUp` (belt only: the Pregel runner re-raises interrupts
    before the retry predicate is ever consulted).
    """
    if isinstance(exc, GraphBubbleUp):
        return False
    if isinstance(exc, ConnectionError | httpx.TransportError):
        return True
    code = getattr(exc, "status_code", None)
    if code is None and isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
    if code is None:
        code = getattr(exc, "code", None)  # google-genai APIError
    return isinstance(code, int) and (code == 429 or 500 <= code < 600)


#: Router only. Not `run_subagent`: after `_run_guarded` that node no longer
#: raises anything but `GraphBubbleUp`, so a policy there would be dead code —
#: and it is non-idempotent, so a retry is exactly the aborted-leg path the
#: dispatch belt exists to catch. Not `chitchat` either: it streams chunks to
#: the client before a failure could occur, so a retry would double-emit.
_ROUTER_RETRY = RetryPolicy(
    max_attempts=3,
    initial_interval=1.0,
    backoff_factor=2.0,
    max_interval=8.0,
    jitter=True,
    retry_on=_is_transient_provider_error,
)


async def _run_guarded(
    build: SubagentBuild, task: str, parent_cfg: RunnableConfig, call_id: str
) -> dict[str, Any]:
    """Invoke one subagent, converting failure into a result instead of a raise.

    Why this exists: LangGraph cancels every in-flight sibling when one `Send`
    task raises a non-`GraphBubbleUp` exception (`pregel/_runner.py`). So before
    this, a single provider hiccup in one specialist discarded the completed
    work of every other specialist in the same parallel stage and failed the
    whole turn.

    Order matters. `GraphBubbleUp` is caught FIRST and re-raised: it is
    `GraphInterrupt` / `NodeInterrupt` / `ParentCommand`, i.e. the entire HITL
    bridge (ADR-0012/0013). Swallowing it would break ask-user and tool
    approval outright.

    `BaseException` is deliberately not caught — `CancelledError`,
    `KeyboardInterrupt` and `SystemExit` must pass through untouched.
    """
    try:
        return await asyncio.wait_for(
            invoke_subagent(
                build=build, task=task, parent_cfg=parent_cfg, call_id=call_id
            ),
            timeout=_SUBAGENT_TIMEOUT_S,
        )
    except GraphBubbleUp:
        raise
    except TimeoutError:
        log.error(
            "subagent.timeout",
            agent=build.name,
            call_id=call_id,
            timeout_s=_SUBAGENT_TIMEOUT_S,
        )
        return _failure_result(
            build.name,
            build.id,
            call_id,
            reason="timeout",
            error=f"timed out after {int(_SUBAGENT_TIMEOUT_S)}s",
        )
    except Exception as exc:
        log.exception("subagent.failed", agent=build.name, call_id=call_id)
        return _failure_result(
            build.name,
            build.id,
            call_id,
            reason="error",
            error=f"{type(exc).__name__}: {str(exc)[:200]}",
        )


def finished_event(
    result: dict[str, Any], stage_idx: int, duration_ms: int
) -> dict[str, Any]:
    """The ``subagent_finished`` activity event for one dispatch result.

    Shared with the direct-agent graph, which has no stages but the same
    per-dispatch story to tell.

    No ``content`` on purpose (ADR-0001): the panel narrates *how*, not *what*.
    ``error`` is an ADDITIVE field on this existing kind, never a new kind — the
    frontend's `isActivityLogEntry` is an allowlist with `default: return false`
    and its reducer switch has no exhaustiveness check, so an unknown kind is
    dropped before the reducer ever sees it with nothing to catch the mistake.
    """
    evt: dict[str, Any] = {
        "kind": "subagent_finished",
        "ts": _now(),
        "stage": stage_idx,
        "call_id": result["call_id"],
        "agent_name": result["agent_name"],
        "agent_id": result.get("agent_id", ""),
        "transcript": result.get("transcript", []),
        "transcript_truncated": bool(result.get("transcript_truncated")),
        "duration_ms": duration_ms,
    }
    if result.get("error"):
        evt["error"] = result["error"]
    return evt


def _dispatch_return(
    result: dict[str, Any],
    stage_idx: int,
    started_evt: dict[str, Any],
    duration_ms: int,
) -> dict[str, Any]:
    """The state update for one finished dispatch, success or failure.

    Shared so the failure paths cannot drift from the success path — that
    divergence is what let the old missing-agent branch hand back a
    differently-shaped result.

    No ``content`` on the event, on purpose (ADR-0001): the panel narrates
    *how*, not *what*. ``error`` is added only when present, and stays on the
    event rather than the message — it can carry a provider's raw response body,
    which must not reach the chat bubble.
    """
    finished_evt = finished_event(result, stage_idx, duration_ms)
    # Ask/answer exchanges, persisted between start and finish so the frontend
    # reducer sees them in causal order.
    #
    # Durable on purpose: the live `subagent_asked_user` custom events die with
    # the browser session, and the transcript cannot stand in for them — it
    # strips message content (the reply) and caps tool args at 200 chars, which
    # an ask_user payload always exceeds (the questions). Without this, a turn
    # you scroll back to tomorrow shows that a specialist asked something but
    # not what, nor what you picked. See DEFERRED.md "Question history in the
    # Activity Panel's subagent row" — whose original plan assumed the
    # transcript carried it, which ADR-0001's slimming made untrue.
    raw_asks: list[dict[str, Any]] = result.get("asks") or []
    asked_evts: list[dict[str, Any]] = [
        {
            "kind": "subagent_asked_user",
            "ts": _now(),
            "call_id": result["call_id"],
            "agent_name": result["agent_name"],
            "agent_id": result["agent_id"],
            "request_id": ask["request_id"],
            "questions": ask["questions"],
            "answers": ask["answers"],
        }
        for ask in raw_asks
    ]
    # Extended thinking, when the agent opted in (ADR-0015). Durable for the
    # same reason the asks are: the panel's whole value is being readable
    # tomorrow, and the transcript strips message content.
    raw_reasoning: list[str] = result.get("reasoning") or []
    reasoning_evts: list[dict[str, Any]] = (
        [
            {
                "kind": "subagent_reasoning",
                "ts": _now(),
                "call_id": result["call_id"],
                "agent_name": result["agent_name"],
                "agent_id": result["agent_id"],
                "blocks": raw_reasoning,
            }
        ]
        if raw_reasoning
        else []
    )
    return {
        "stage_results": [result],
        "stage_outputs": {
            stage_idx: [
                {
                    "agent_name": result["agent_name"],
                    "call_id": result["call_id"],
                    # The prose note, not the technical error — a dependent
                    # stage should read "could not complete", not a traceback.
                    "content": result["content"],
                }
            ]
        },
        "activity_log": [started_evt, *asked_evts, *reasoning_evts, finished_evt],
    }


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _settle_builds(
    agent_ids: list[str],
    settled: list[Any],
) -> tuple[list[SubagentBuild], dict[str, str]]:
    """Split a ``gather(..., return_exceptions=True)`` result into builds + errors.

    A failed agent is represented by **absence**, not by a placeholder: it is
    simply missing from the registry, so it never reaches the router prompt, the
    router's own name validation rejects it if the model hallucinates it anyway,
    and the existing ``build is None`` branch in dispatch is the final backstop.
    No new state to keep consistent.

    Self-healing: the supervisor cache has a 60 s TTL, so fixing the agent's
    config brings it back on the next build without a restart.
    """
    builds: list[SubagentBuild] = []
    errors: dict[str, str] = {}
    for aid, item in zip(agent_ids, settled, strict=True):
        if isinstance(item, BaseException):
            errors[aid] = f"{type(item).__name__}: {str(item)[:200]}"
            log.error("subagent.build_failed", agent_id=aid, error=errors[aid])
        else:
            builds.append(item)
    return builds, errors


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


# Dispatch wall-clock start, keyed by the plan's deterministic ``call_id``.
#
# ``run_subagent_node`` re-runs from the top on every HITL resume, so a plain
# local ``t0`` restarts and ``duration_ms`` ends up measuring only the leg after
# the user's last answer — a subagent the user spent two minutes answering
# reports a few hundred ms. Keying on ``call_id`` (stable across replays,
# sealed into the plan by the router) makes the timer survive the pause.
#
# Entries are dropped when the dispatch completes; the cap bounds abandoned
# ones (process restart mid-turn, node error). Losing an entry only costs
# accuracy — the fallback is the old post-resume-only measurement.
_dispatch_started_at: dict[str, float] = {}

_DISPATCH_TIMER_MAX = 2048


def _dispatch_start(call_id: str) -> float:
    """Wall-clock start for ``call_id``, created once and reused across resumes."""
    t0 = _dispatch_started_at.get(call_id)
    if t0 is None:
        t0 = time.monotonic()
        _dispatch_started_at[call_id] = t0
        while len(_dispatch_started_at) > _DISPATCH_TIMER_MAX:
            _dispatch_started_at.pop(next(iter(_dispatch_started_at)), None)
    return t0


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


async def build_supervisor(
    user_id: str | None = None,
    *,
    checkpointer: Checkpointer = None,
) -> Any:
    """Return a compiled supervisor graph for ``user_id`` (default: solo owner).

    ``checkpointer`` defaults to ``None``, which means "inherit" — the Agent
    Server injects its own saver into every factory graph on every run
    (``langgraph_api.graph`` does ``copy(update={"checkpointer": ...})``), so
    compiling one in here only added a second connection pool and a duplicate
    ``setup()`` that created tables nobody read. The shared-saver invariant the
    HITL bridge depends on (ADR-0012) still holds; the server provides it.

    The parameter exists so tests can inject an ``InMemorySaver`` and drive a
    thread across turns. Typed ``Checkpointer`` rather than
    ``BaseCheckpointSaver | None`` because ``False`` ("never inherit") is a
    meaningful third value.
    """
    user_id = user_id or current_app_config().owner_id

    settings = await _load_supervisor_settings(user_id)
    stamp = settings["updated_at"].isoformat()

    cached = _cache.get(user_id)
    now = time.time()
    if cached and cached.settings_stamp == stamp and cached.expires_at > now:
        return cached.graph

    agent_ids = await _list_visible_agents(user_id)
    # ``return_exceptions=True`` is what keeps one broken agent from taking down
    # every agent. Without it a single failing build — most realistically an
    # agent whose model was removed from the catalog, which now raises
    # ``UnknownModelError`` by design — propagated out of the gather and the
    # whole supervisor failed to compile, so chat was down for everything.
    settled = await asyncio.gather(
        *(build_subagent(aid) for aid in agent_ids), return_exceptions=True
    )
    builds, build_errors = _settle_builds(agent_ids, settled)
    registry: dict[str, SubagentBuild] = {b.name: b for b in builds}

    log.info(
        "supervisor.build",
        user_id=user_id,
        model=settings["supervisor_model"],
        subagents=[b.name for b in builds],
        build_errors=sorted(build_errors),
    )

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
    # Non-streaming (see model_registry.structured_output). `model` itself
    # stays streaming — the chitchat path below relies on it.
    router_model = model_registry.structured_output(model, PlanLLM)

    router_system = build_router_system_prompt(
        routing_prompt_extra=settings["routing_prompt"] or "",
        registry=[(b.name, b.description) for b in builds],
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

        # No ``stages`` here on purpose. The panel reads only ``mode`` and
        # ``rationale``; the plan's task strings are already carried per-agent
        # in ``subagent_started.task``, and after dependency splicing each task
        # can hold up to ``_DEP_SPLICE_CAP`` bytes of upstream context. Copying
        # the whole plan into the cumulative ``activity_log`` duplicated all of
        # that, forever, for nothing. The plan lives in ``state["plan"]``.
        activity_evt: dict[str, Any] = {
            "kind": "router_decided",
            "ts": _now(),
            "mode": plan_dict["mode"],
            "rationale": plan_dict["rationale"],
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
        # Bounded: this runs BEFORE the first token of the reply, so a memory
        # server that accepts the connection and then stalls delayed the user's
        # whole turn. The helper's own try/except catches a *dead* server; only
        # a deadline catches a slow one. Degrades to no profile, which is
        # exactly the pre-Step-4 behaviour.
        try:
            profile_block = await asyncio.wait_for(
                get_user_profile_block(user_id), timeout=_MEMORY_RECALL_TIMEOUT_S
            )
        except Exception as exc:  # includes TimeoutError (an OSError subclass)
            log.warning("memory.recall_skipped", error=str(exc))
            profile_block = ""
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
            # Router validates names, and a failed build is represented by
            # absence — so this is the "agent vanished between plan and
            # dispatch" case. Same shape as any other failure now.
            log.error("subagent.missing_at_dispatch", agent=agent_name)
            result = _failure_result(
                agent_name, "", call_id, reason="missing", error="not in registry at dispatch"
            )
            result["stage"] = stage_idx
            return _dispatch_return(result, stage_idx, started_evt, duration_ms=0)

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
        # Emit ONCE per call_id, not once per leg. This node re-runs from the
        # top on every HITL resume, so an unconditional emit re-announced the
        # subagent as freshly started each time the user answered a question —
        # against the documented rule that side effects before `interrupt()`
        # must be idempotent. `_dispatch_started_at` already holds an entry from
        # the first leg until the dispatch completes, so its absence *is* the
        # fresh-vs-resume signal; read it before `_dispatch_start` creates one.
        first_leg = call_id not in _dispatch_started_at

        # Survives HITL pauses — this node re-runs from the top on resume, so a
        # local t0 would only time the leg after the user's last answer.
        t0 = _dispatch_start(call_id)

        if first_leg:
            try:
                from langgraph.config import get_stream_writer

                writer = get_stream_writer()
                if writer is not None:
                    writer(started_evt)
            except Exception:  # pragma: no cover - not inside a streaming context
                pass

        result = await _run_guarded(build, task, parent_cfg, call_id)
        duration_ms = int((time.monotonic() - t0) * 1000)
        # Reached only when the dispatch is over — success or failure. An
        # interrupt propagates out of _run_guarded, deliberately leaving the
        # entry in place for the resumed leg.
        _dispatch_started_at.pop(call_id, None)
        result["stage"] = stage_idx
        return _dispatch_return(result, stage_idx, started_evt, duration_ms)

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
    g.add_node("router", router_node, retry_policy=_ROUTER_RETRY)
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
            # Surfaced in LangSmith so "why did my agent stop being offered?"
            # is answerable from a trace rather than only from container logs.
            "build_errors": build_errors,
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
