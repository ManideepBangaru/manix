"""Direct subagent invocation helper for the supervisor's ``run_subagent`` node.

Replaces the v1.0 ``subagent_as_tool`` wrapping. Subagents are no longer
exposed to the supervisor as ``transfer_to_<name>`` ReAct tools — the
supervisor's custom graph dispatches them directly via this module.

The two invariants preserved from v1.0:
  1. **Shared checkpointer** — the subagent shares the parent's ``thread_id``
     and the process-wide ``PostgresSaver`` so HITL ``interrupt()`` bubbles
     through cleanly. Resume via ``Command(resume=...)`` on the parent thread
     re-enters this dispatch with the same ``checkpoint_ns`` (because the
     call_id is sealed into the supervisor's plan state) and the subagent
     picks up from its persisted checkpoint.
  2. **Lock-config-per-thread** — first call on a (thread, agent) pair
     snapshots the agent's current ``version`` into ``thread.metadata``;
     subsequent calls warn on drift. Strict replay needs an
     ``agent_config_versions`` history table (DEFERRED.md).

The key change vs v1.0: ``checkpoint_ns = f"sub:{safe}:{call_id}"`` keeps
the subagent's internal ``messages`` channel **out of** the supervisor
thread's `messages` history. That's what removes the "duplicate user
turn" bubble from the UI.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, cast

from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.errors import GraphInterrupt
from langgraph.types import Command, Interrupt, interrupt
from langsmith import tracing_context

from harness.lg_client import client as lg_client
from harness.logging_setup import get_logger
from harness.subagent_factory import SubagentBuild, seed_files
from harness.tools.ask_user import ask_user_context, normalise_answer_entries

try:  # writer is only available inside a LangGraph node context
    from langgraph.config import get_stream_writer as _get_stream_writer
except Exception:  # pragma: no cover - defensive for older langgraph
    _get_stream_writer = None  # type: ignore[assignment]

# Per-subagent-call transcript caps. We only need enough for users to see
# *how* the subagent answered; the full record lives in LangSmith.
_TRANSCRIPT_MAX_MESSAGES = 120
# Tool-call args are the only variable-size field left in a projected message
# (see ``_project_message`` — message content is deliberately not carried).
# The panel renders at most 80 chars of args (`ARGS_PREVIEW_MAX` in
# activityReducer.ts); 200 leaves headroom for a longer preview without paying
# for it in state that accumulates for the life of the thread.
_TRANSCRIPT_MAX_ARG_CHARS = 200

#: Ceiling on concurrent work inside ONE subagent (sub-sub-agents + tool calls).
#: Wide enough that genuine parallelism still happens — the point of the
#: feature — and narrow enough that one turn cannot open a dozen provider
#: connections at once.
_SUBAGENT_MAX_CONCURRENCY = 5

log = get_logger(__name__)


_SAFE = re.compile(r"[^a-zA-Z0-9_]+")


def sanitize(name: str) -> str:
    return _SAFE.sub("_", name).strip("_")


# ---------------------------------------------------------------------------
# Lock-config-per-thread snapshot (moved verbatim from v1.0 subagent_as_tool)
# ---------------------------------------------------------------------------


# Process memo: (thread_id, agent_id) → the version this thread is LOCKED to.
#
# It must hold the snapshotted *value*, not merely the fact that a snapshot
# happened. Memoising only the fact and returning ``current_version`` on a hit
# meant every dispatch after the first reported whatever the version is *now* —
# so ``agent_config_version``, the LangSmith ``version:`` tag and the trace
# metadata all drifted to current, and the drift check below was skipped
# entirely (``agent.version_drift`` could never fire twice for a thread).
#
# Bounded: thread metadata in Postgres is the source of truth, so evicting an
# entry is always safe — the next dispatch just re-reads and re-derives it.
_snapshotted: dict[tuple[str, str], int] = {}

_SNAPSHOT_MEMO_MAX = 2048


def _memoise_snapshot(key: tuple[str, str], version: int) -> None:
    """Record the locked version, evicting oldest-first past the cap."""
    _snapshotted[key] = version
    while len(_snapshotted) > _SNAPSHOT_MEMO_MAX:
        _snapshotted.pop(next(iter(_snapshotted)), None)


def _warn_if_drifted(
    thread_id: str, agent_id: str, snapshotted: int, current_version: int
) -> None:
    if snapshotted != current_version:
        log.warning(
            "agent.version_drift",
            thread_id=thread_id,
            agent_id=agent_id,
            snapshotted=snapshotted,
            current=current_version,
            note="loading current version; history table needed for strict replay",
        )


# Serialises the read-modify-write of ``thread.metadata`` per thread.
#
# ``threads.update`` replaces the metadata column wholesale, so two dispatches
# snapshotting the same thread concurrently can lose one agent's entry: both
# read the old metadata, both merge their own agent in, and the second write
# clobbers the first. Parallel stages make this the common case, not the rare
# one — in the production thread that motivated ADR-0013, both subagents called
# this within the same millisecond.
_thread_locks: dict[str, asyncio.Lock] = {}


def _thread_lock(thread_id: str) -> asyncio.Lock:
    lock = _thread_locks.get(thread_id)
    if lock is None:
        lock = asyncio.Lock()
        _thread_locks[thread_id] = lock
        while len(_thread_locks) > _SNAPSHOT_MEMO_MAX:
            oldest = next(iter(_thread_locks))
            if oldest == thread_id:  # never evict the one we just handed out
                break
            _thread_locks.pop(oldest, None)
    return lock


async def _ensure_version_snapshot(
    thread_id: str, agent_id: str, current_version: int
) -> int:
    key = (thread_id, agent_id)
    memo = _snapshotted.get(key)
    if memo is not None:
        _warn_if_drifted(thread_id, agent_id, memo, current_version)
        return memo
    try:
        async with _thread_lock(thread_id):
            # Re-check under the lock: a sibling dispatch may have snapshotted
            # this same (thread, agent) while we waited.
            memo = _snapshotted.get(key)
            if memo is not None:
                _warn_if_drifted(thread_id, agent_id, memo, current_version)
                return memo

            api = lg_client()
            existing = await api.threads.get(thread_id)
            if existing is None:
                # No thread to snapshot into — don't memoise, or we'd pin a
                # value we never persisted. Retry on the next call.
                return current_version
            meta = dict(existing.get("metadata") or {})
            versions = dict(meta.get("agent_versions") or {})
            snapped = versions.get(agent_id)
            if snapped is None:
                versions[agent_id] = current_version
                # Merge: ``threads.update`` replaces metadata wholesale, so a
                # partial patch would wipe owner_id, title and branch pointers.
                await api.threads.update(
                    thread_id, metadata={**meta, "agent_versions": versions}
                )
                _memoise_snapshot(key, current_version)
                return current_version
            snapped_int = int(snapped)
            _memoise_snapshot(key, snapped_int)
            _warn_if_drifted(thread_id, agent_id, snapped_int, current_version)
            return snapped_int
    except Exception as e:  # pragma: no cover - best-effort
        log.warning("agent.version_snapshot_failed", thread_id=thread_id, error=str(e))
        return current_version


# ---------------------------------------------------------------------------
# HITL interrupt bridge (ADR-0012)
# ---------------------------------------------------------------------------


async def _get_state_safe(graph: Any, cfg: RunnableConfig) -> Any:
    """Return the subagent's persisted StateSnapshot, or ``None`` if unreadable.

    A brand-new ``checkpoint_ns`` has no state yet; treat any read failure as
    "fresh" so the caller drives the subagent with the task.
    """
    try:
        return await graph.aget_state(cfg)
    except Exception as e:  # pragma: no cover - defensive (never-run ns, backend blip)
        log.warning("subagent.get_state_failed", error=str(e))
        return None


def _pending_interrupt(snapshot: Any) -> Interrupt | None:
    """First pending ``Interrupt`` for a subagent snapshot, or ``None``.

    Prefers the aggregated ``snapshot.interrupts`` (langgraph surfaces interrupts
    from the graph and its subgraphs there); falls back to per-task interrupts
    for cross-version defensiveness.
    """
    if snapshot is None:
        return None
    interrupts = getattr(snapshot, "interrupts", None) or ()
    if interrupts:
        return interrupts[0]
    for task in getattr(snapshot, "tasks", None) or ():
        task_ints = getattr(task, "interrupts", None) or ()
        if task_ints:
            return task_ints[0]
    return None


def _tag_payload(payload: Any, build: SubagentBuild, call_id: str) -> Any:
    """Stamp the asking subagent's identity onto an interrupt payload.

    With parallel-stage HITL (ADR-0013) more than one subagent can be paused at
    once, so the card must say *which* specialist is asking. The frontend keys
    answers by LangGraph's own ``Interrupt.id``; these fields are for display
    and for correlating the card with its Activity Panel row.

    These three fields are **overwritten, not defaulted**: they are facts of the
    dispatch that is raising the interrupt, not opinions of whatever produced
    the payload. ``ask_user`` sets them from contextvars this dispatch bound, so
    overwriting is a no-op there; ``tool_approval`` payloads carry no identity at
    all. Trusting the payload instead would let a stale or absent value put the
    wrong agent's name on a card — harmless with one pause, actively misleading
    with two.

    Non-dict payloads are passed through untouched — we never rewrite a shape
    we don't own.
    """
    if not isinstance(payload, dict):
        return payload
    tagged: dict[str, Any] = dict(payload)  # type: ignore[arg-type]
    tagged["call_id"] = call_id
    tagged["agent"] = build.name
    tagged["agent_id"] = build.id
    return tagged


# ---------------------------------------------------------------------------
# Dispatch
# ---------------------------------------------------------------------------


async def invoke_subagent(
    build: SubagentBuild,
    task: str,
    parent_cfg: RunnableConfig,
    call_id: str,
) -> dict[str, Any]:
    """Invoke ``build.graph`` under an isolated ``checkpoint_ns``.

    Returns a SubResult dict: ``{"agent_name", "agent_id", "content", "call_id"}``.

    ``call_id`` MUST be deterministic across replays of the same supervisor
    state — generate it once in the router/stage_runner and persist it into
    the plan. Re-using it here means HITL resume re-enters the same
    subagent checkpoint stream rather than starting a fresh one.
    """
    safe = sanitize(build.name)

    parent_configurable = dict(parent_cfg.get("configurable", {}) or {})
    thread_id = parent_configurable.get("thread_id")

    snapshot_version = build.version
    if thread_id:
        snapshot_version = await _ensure_version_snapshot(
            str(thread_id), build.id, build.version
        )

    # Drop the parent's checkpoint pointer keys but KEEP thread_id. Then set
    # checkpoint_ns to isolate the child's message channel from the parent's.
    configurable = {
        k: v
        for k, v in parent_configurable.items()
        if k not in ("checkpoint_id", "checkpoint_map", "checkpoint_ns")
    }
    configurable.update(
        {
            "checkpoint_ns": f"sub:{safe}:{call_id}",
            "agent_config_id": build.id,
            "agent_config_version": snapshot_version,
        }
    )
    # Cap how many sub-sub-agents and tool calls one specialist runs at once.
    #
    # deepagents deliberately encourages parallel delegation ("launch multiple
    # agents concurrently whenever possible" is in its own prompt), and
    # `create_agent` turns each pending tool call into its own `Send`, so the
    # fan-out width is whatever the model decided to emit — unbounded. Ten
    # simultaneous children means ten simultaneous provider calls on one key,
    # which is how you collect 429s.
    #
    # `max_concurrency` is a plain RunnableConfig key honoured by the Pregel
    # executor as a semaphore. It bounds the children, not the specialists: the
    # supervisor's own stage fan-out runs on the parent config.
    child_cfg: RunnableConfig = {
        **parent_cfg,
        "configurable": configurable,
        "max_concurrency": _SUBAGENT_MAX_CONCURRENCY,
    }

    log.info(
        "subagent.invoke",
        thread_id=str(thread_id) if thread_id else None,
        agent=build.name,
        agent_id=build.id,
        call_id=call_id,
        checkpoint_ns=configurable["checkpoint_ns"],
    )

    project = f"harness-{sanitize(build.owner_id)}-{safe}"
    tags = [
        "subagent",
        f"agent:{safe}",
        f"agent_id:{build.id}",
        f"owner:{sanitize(build.owner_id)}",
        f"version:{snapshot_version}",
        f"call:{call_id}",
    ]
    metadata: dict[str, Any] = {
        "is_supervisor": False,
        "agent_id": build.id,
        "agent_name": build.name,
        "agent_version": snapshot_version,
        "owner_id": build.owner_id,
        "call_id": call_id,
    }
    if thread_id:
        metadata["thread_id"] = str(thread_id)
        tags.append(f"thread:{thread_id}")

    # Stream-drive the subagent so we can emit live "thinking" deltas via the
    # parent's StreamWriter. The final state is taken from the last "values"
    # payload — behaviourally equivalent to ainvoke for downstream consumers.
    writer = None
    if _get_stream_writer is not None:
        try:
            writer = _get_stream_writer()
        except Exception:  # pragma: no cover - not inside a node context
            writer = None

    seen_tool_call_ids: set[str] = set()
    # Live reasoning, emitted as the agent loops so the panel fills in during a
    # long dispatch instead of appearing whole at the end. The durable record is
    # still read from the final state below — per ADR-0015 the live event is an
    # optimisation, never the record, so if the stream turns out to carry
    # nothing (as it did in one production run we could not explain) the panel
    # simply behaves as it did before.
    live_reasoning: list[str] = []
    seen_reasoning_ids: set[str] = set()
    # Counters for one question that source-reading has repeatedly failed to
    # answer: does anything actually reach the live path? Three things can be
    # false independently — no writer, no message payloads, no events emitted —
    # and they look identical from the UI.
    stream_counts = {"messages": 0, "values": 0, "tool_events": 0, "reasoning_events": 0}
    # The ask_user exchanges this dispatch resolved, in order. Returned so the
    # node can persist them: the live custom events are the only other record
    # and they die with the browser session.
    asks: list[dict[str, Any]] = []

    async def _drive(drive_input: Any) -> tuple[dict[str, Any], Interrupt | None]:
        """Stream one leg of the subagent; return (values, pending_interrupt).

        ``drive_input`` is a fresh ``{"messages": [...]}`` on the first leg and a
        ``Command(resume=...)`` on every resume leg. The pending interrupt is read
        back authoritatively from the checkpoint so we don't depend on whether the
        interrupt was yielded as an ``__interrupt__`` update or raised as a
        ``GraphInterrupt`` by nested middleware.
        """
        final_state: dict[str, Any] = {}
        try:
            astream_iter: Any = build.graph.astream(
                drive_input, config=child_cfg, stream_mode=["messages", "values"]
            )
            async for event in astream_iter:
                mode: Any
                payload: Any
                mode, payload = event
                if mode == "messages":
                    stream_counts["messages"] += 1
                    stream_counts["tool_events"] += _emit_message_chunk(
                        writer, payload, build, call_id, seen_tool_call_ids
                    )
                    stream_counts["reasoning_events"] += _emit_reasoning_chunk(
                        writer, payload, build, call_id,
                        live_reasoning, seen_reasoning_ids,
                    )
                elif mode == "values" and isinstance(payload, dict):
                    state_payload: dict[str, Any] = cast("dict[str, Any]", payload)
                    final_state = state_payload
                    stream_counts["values"] += 1
                    # Live narration is driven off `values`, not `messages`.
                    #
                    # In production the `messages` channel yields nothing from
                    # this nested stream — measured, `messages=0`, with a
                    # working writer — and four spikes (bare, nested one and
                    # two deep, with our checkpoint_ns, and called from inside
                    # a node) all failed to reproduce it. Rather than keep
                    # hunting, narrate from the channel that demonstrably
                    # arrives: `final_state` is built from it, and the answer
                    # has always worked.
                    #
                    # `values` is the whole subagent state after each superstep,
                    # so this is a full re-scan each time, not a delta — which
                    # is why both emitters below are idempotent and cumulative.
                    stream_counts["tool_events"] += _emit_tool_calls_from_state(
                        writer, state_payload, build, call_id, seen_tool_call_ids
                    )
                    stream_counts["reasoning_events"] += _emit_reasoning_from_state(
                        writer, state_payload, build, call_id,
                        live_reasoning, seen_reasoning_ids,
                    )
        except GraphInterrupt:
            # The subagent paused; authoritative payload + state come from
            # aget_state below. Do NOT let this escape as a node error.
            pass
        snapshot = await _get_state_safe(build.graph, child_cfg)
        pending = _pending_interrupt(snapshot)
        values = final_state or (getattr(snapshot, "values", None) or {})
        return values, pending

    with (
        tracing_context(project_name=project, tags=tags, metadata=metadata),
        # Bind contextvars the ask_user tool reads. Re-bound on resume because
        # invoke_subagent re-enters from the top after Command(resume=...).
        ask_user_context(call_id=call_id, agent_name=build.name, agent_id=build.id),
    ):
        # LangGraph re-runs this node from the top on resume, so the checkpoint —
        # not local state — is the source of truth for fresh-vs-resume.
        snapshot = await _get_state_safe(build.graph, child_cfg)
        pending = _pending_interrupt(snapshot)
        values: dict[str, Any] = getattr(snapshot, "values", None) or {}

        # Refuse to resume a leg that was ABORTED rather than paused.
        #
        # A dispatch cancelled mid-flight (the `_run_guarded` deadline) leaves
        # this namespace with messages, no pending interrupt, and `next != ()`.
        # Re-entering would fall through to the "already complete" path below
        # and return the last message as the answer — for an early abort, that
        # is the task text echoed back at the user as if the specialist had
        # written it.
        #
        # No current path re-enters after an abort (the node does not retry, and
        # only interrupted tasks re-run on resume), so this is a belt. It turns
        # a future silent masquerade into a loud failure that `_run_guarded`
        # converts into an honest "could not complete".
        if pending is None and values.get("messages") and getattr(snapshot, "next", ()):
            raise RuntimeError(
                f"aborted earlier leg in {configurable['checkpoint_ns']}: "
                "unfinished work with no pending interrupt"
            )

        if pending is None and not values.get("messages"):
            # Fresh dispatch — drive the subagent with the task.
            # Seed the virtual filesystem on the FIRST leg only — resume legs
            # drive with `Command(resume=...)`, and the files are already in the
            # subagent's checkpoint by then.
            #
            # This is where always-mode skill assets actually reach the agent.
            # They used to be monkeypatched onto `graph.ainvoke`, which this
            # dispatch never calls (it streams), so in production they were
            # silently dropped — only the Test panel's ainvoke path saw them,
            # and even there the shape was wrong.
            values, pending = await _drive(
                {
                    "messages": [HumanMessage(content=task)],
                    **seed_files(build.initial_files),
                }
            )

        # Interrupt bridge (ADR-0012, extended to parallel stages by ADR-0013):
        # surface each subagent interrupt to the supervisor thread — pausing the
        # turn and rendering the card — then resume the subagent with the
        # decision. Loops for multi-approval.
        #
        # This node runs as its own LangGraph task (one ``Send`` per subagent),
        # so calling ``interrupt()`` here pauses only *this* branch. Siblings in
        # the same stage are NOT cancelled — they run to completion in the same
        # superstep, which is what lets one specialist ask while another keeps
        # working. When several ask at once LangGraph accumulates them and the
        # frontend drains ``stream.interrupts`` one at a time, keyed by
        # ``Interrupt.id``; no queue of our own is needed.
        while pending is not None:
            payload = _tag_payload(pending.value, build, call_id)
            log.info(
                "subagent.hitl_pause",
                agent=build.name,
                call_id=call_id,
                interrupt_type=(
                    payload.get("type") if isinstance(payload, dict) else None
                ),
            )
            # Supervisor-level pause: raises GraphInterrupt on the first hit
            # (frontend renders the card); returns the decision on resume.
            decision = interrupt(payload)
            _record_ask(asks, payload, decision)
            values, pending = await _drive(Command(resume=decision))

    result: dict[str, Any] = values or {}

    msgs: list[BaseMessage] = result.get("messages", []) or []

    # Reasoning is read off the FINAL messages, not off the stream.
    #
    # The first cut hooked `_drive`'s messages stream and collected nothing in
    # production, with the flag, provider, model and transport all verified —
    # which is what made it so confusing to diagnose. Reading here produced
    # blocks on the very next run.
    #
    # **Why the stream was empty is not established.** The obvious suspect —
    # LangGraph dropping nested-graph messages without `subgraphs=True` — did
    # not reproduce in a spike (a one- and two-level nest both still surfaced
    # the message at `ns=()`), so it is not recorded as the reason.
    #
    # What justifies reading here is that it depends on no stream semantics at
    # all: the returned state carries every message the subagent produced, with
    # no emitter, dedupe set or namespace gate in between.
    reasoning, seen_kinds = _reasoning_from_messages(msgs)
    log.info(
        "subagent.live_stream",
        agent=build.name,
        call_id=call_id,
        writer_available=writer is not None,
        **stream_counts,
    )

    log.info(
        "subagent.reasoning_captured",
        agent=build.name,
        call_id=call_id,
        blocks=len(reasoning),
        chars=sum(len(b) for b in reasoning),
        # Distinguishes "the provider withheld the summary" (no `reasoning`
        # kind present at all) from "we looked in the wrong place" (it is
        # there and we collected none).
        block_kinds=sorted(seen_kinds),
    )
    if not msgs:
        content = "(subagent returned no messages)"
    else:
        content = _message_text(msgs[-1])

    transcript, truncated = _serialize_transcript(msgs)

    return {
        "agent_name": build.name,
        "agent_id": build.id,
        "content": content,
        "call_id": call_id,
        "transcript": transcript,
        "transcript_truncated": truncated,
        "asks": asks,
        "reasoning": reasoning,
    }


#: Reasoning is verbose — a 5k-token thinking budget is roughly 20 KB per model
#: call, and a dispatch makes several. `activity_log` is cumulative for the life
#: of the thread and re-sent on every `values` event, so this is the same cost
#: `_project_message` was written to eliminate. Head-retained: the opening of a
#: thought says what it is about; the tail is where it repeats itself.
_REASONING_CAP_CHARS = 4000


def _emit_reasoning_chunk(
    writer: Any,
    payload: Any,
    build: SubagentBuild,
    call_id: str,
    acc: list[str],
    seen_ids: set[str],
) -> int:
    """Emit reasoning as it arrives, one event per model call that produced any.

    Returns how many events it emitted, for the same reason
    `_emit_message_chunk` does: "this message had no reasoning" and "there was
    no writer" are indistinguishable from the outside.

    Sends the **cumulative** list every time rather than a delta, so the event
    is idempotent and interchangeable with the durable `activity_log` entry:
    the frontend reducer replaces on both, and a replayed or duplicated event
    cannot double a thought up.

    Deduped on message id, because the same message can legitimately reach the
    stream more than once.
    """
    if writer is None or not isinstance(payload, tuple):
        return 0
    parts = cast("tuple[Any, ...]", payload)
    if len(parts) < 1:
        return 0
    chunk: Any = parts[0]
    mid_any: Any = getattr(chunk, "id", None)
    mid = mid_any if isinstance(mid_any, str) else None
    if mid is not None and mid in seen_ids:
        return 0

    blocks, _ = _reasoning_from_messages([cast("BaseMessage", chunk)])
    if not blocks:
        return 0
    if mid is not None:
        seen_ids.add(mid)

    # Respect the same budget the durable record uses, so the live view can
    # never show more than the turn will keep.
    for text_val in blocks:
        used = sum(len(t) for t in acc)
        if used >= _REASONING_CAP_CHARS:
            break
        room = _REASONING_CAP_CHARS - used
        acc.append(text_val[:room] + "…" if len(text_val) > room else text_val)

    try:
        writer(
            {
                "kind": "subagent_reasoning",
                "ts": _now_iso_dispatch(),
                "call_id": call_id,
                "agent_name": build.name,
                "agent_id": build.id,
                "blocks": list(acc),
            }
        )
        return 1
    except Exception:  # pragma: no cover - defensive
        return 0


def _now_iso_dispatch() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat()


def _state_messages(payload: dict[str, Any]) -> list[Any]:
    raw: Any = payload.get("messages")
    return cast("list[Any]", raw) if isinstance(raw, list) else []


def _emit_tool_calls_from_state(
    writer: Any,
    payload: dict[str, Any],
    build: SubagentBuild,
    call_id: str,
    seen_tool_call_ids: set[str],
) -> int:
    """Emit `subagent_tool_call` for calls not yet announced.

    Re-scans the whole message list each superstep; `seen_tool_call_ids` is what
    makes that idempotent, and it was already there for the old stream path.
    """
    if writer is None:
        return 0
    emitted = 0
    for m in _state_messages(payload):
        raw_calls: Any = getattr(m, "tool_calls", None) or []
        if not isinstance(raw_calls, list):
            continue
        for tc_any in cast("list[Any]", raw_calls):
            if not isinstance(tc_any, dict):
                continue
            tc: dict[str, Any] = cast("dict[str, Any]", tc_any)
            name_any: Any = tc.get("name")
            if not isinstance(name_any, str) or not name_any:
                continue
            id_any: Any = tc.get("id")
            tc_id = id_any if isinstance(id_any, str) else None
            if tc_id:
                if tc_id in seen_tool_call_ids:
                    continue
                seen_tool_call_ids.add(tc_id)
            try:
                writer(
                    {
                        "kind": "subagent_tool_call",
                        "call_id": call_id,
                        "agent_name": build.name,
                        "agent_id": build.id,
                        "tool_call_id": tc_id,
                        "tool_name": name_any,
                        "args": tc.get("args"),
                    }
                )
                emitted += 1
            except Exception:  # pragma: no cover - defensive
                pass
    return emitted


def _emit_reasoning_from_state(
    writer: Any,
    payload: dict[str, Any],
    build: SubagentBuild,
    call_id: str,
    acc: list[str],
    seen_ids: set[str],
) -> int:
    """Emit the cumulative reasoning whenever a superstep added more.

    Deduped on message id so the re-scan cannot re-add a thought, and silent
    when nothing new arrived so a long tool loop does not push an identical
    event every superstep.
    """
    if writer is None:
        return 0
    grew = False
    for m in _state_messages(payload):
        mid_any: Any = getattr(m, "id", None)
        mid = mid_any if isinstance(mid_any, str) else None
        if mid is not None and mid in seen_ids:
            continue
        blocks, _ = _reasoning_from_messages([cast("BaseMessage", m)])
        if not blocks:
            continue
        if mid is not None:
            seen_ids.add(mid)
        for text_val in blocks:
            used = sum(len(t) for t in acc)
            if used >= _REASONING_CAP_CHARS:
                break
            room = _REASONING_CAP_CHARS - used
            acc.append(text_val[:room] + "…" if len(text_val) > room else text_val)
            grew = True
    if not grew:
        return 0
    try:
        writer(
            {
                "kind": "subagent_reasoning",
                "ts": _now_iso_dispatch(),
                "call_id": call_id,
                "agent_name": build.name,
                "agent_id": build.id,
                "blocks": list(acc),
            }
        )
        return 1
    except Exception:  # pragma: no cover - defensive
        return 0


def _reasoning_from_messages(
    msgs: list[BaseMessage],
) -> tuple[list[str], set[str]]:
    """Pull reasoning text out of a finished dispatch's messages.

    Returns the capped blocks plus every content-block kind seen, so the caller
    can log the difference between "the provider sent no reasoning" and "we
    failed to read the reasoning it sent".

    Both providers are handled by one path: LangChain normalises Anthropic's
    `{"type": "thinking", "thinking": ...}` and OpenAI's `{"type": "reasoning",
    "summary": [{"type": "summary_text", ...}]}` into the same
    `{"type": "reasoning", "reasoning": "..."}` block — one per summary entry
    in OpenAI's case. Pinned by
    `tests/test_nostream_reasoning_reach.py`.
    """
    out: list[str] = []
    kinds: set[str] = set()
    used = 0
    for m in msgs:
        try:
            # `content_blocks` parses `content` lazily, so this can raise on a
            # shape LangChain does not recognise. A malformed block must not
            # fail the dispatch it was only narrating.
            blocks: Any = getattr(m, "content_blocks", None)
        except Exception:  # pragma: no cover - lazy parse on exotic content
            continue
        if not isinstance(blocks, list):
            continue
        for block_any in cast("list[Any]", blocks):
            if not isinstance(block_any, dict):
                continue
            block = cast("dict[str, Any]", block_any)
            kind_any: Any = block.get("type")
            if isinstance(kind_any, str):
                kinds.add(kind_any)
            if kind_any != "reasoning":
                continue
            text_any: Any = block.get("reasoning")
            if not isinstance(text_any, str) or not text_any.strip():
                continue
            text_val: str = text_any.strip()
            if used >= _REASONING_CAP_CHARS:
                return out, kinds
            room = _REASONING_CAP_CHARS - used
            if len(text_val) > room:
                out.append(text_val[:room] + "…")
                return out, kinds
            out.append(text_val)
            used += len(text_val)
    return out, kinds


def _record_ask(
    asks: list[dict[str, Any]],
    payload: Any,
    decision: Any,
) -> None:
    """Capture one resolved ask_user exchange for the durable activity log.

    Only ``ask_user``: ``tool_approval`` interrupts come through the same loop
    and are a different thing — an approval is not a question with an answer.

    The node re-runs from the top on every resume leg, and a replayed
    ``interrupt()`` returns its cached decision without pausing, so this is
    reached once per leg per ask. ``request_id`` dedupes — it hashes the
    questions, so the same ask cannot be recorded twice.
    """
    if not isinstance(payload, dict):
        return
    payload_dict: dict[str, Any] = payload  # type: ignore[assignment]
    if payload_dict.get("type") != "ask_user":
        return
    request_id = payload_dict.get("request_id")
    if not isinstance(request_id, str):
        return
    if any(a.get("request_id") == request_id for a in asks):
        return
    raw_questions: Any = payload_dict.get("questions")
    if not isinstance(raw_questions, list):
        return
    answers = normalise_answer_entries(decision)
    asks.append(
        {
            "request_id": request_id,
            "questions": cast("list[Any]", raw_questions),
            # ``None`` means the resume payload was not an answer set at all —
            # kept distinct from "answered nothing" so the panel can say so.
            "answers": answers,
        }
    )


# ---------------------------------------------------------------------------
# Live-stream emission
# ---------------------------------------------------------------------------


def _emit_message_chunk(
    writer: Any,
    payload: Any,
    build: SubagentBuild,
    call_id: str,
    seen_tool_call_ids: set[str],
) -> int:
    """Translate a (chunk, metadata) tuple from astream into tool-call events.

    Returns how many events it emitted, so the caller can tell "no tool calls
    in this message" from "no writer to emit through".

    Per ADR-0001 the panel narrates *how*, not *what*: subagent text deltas
    are deliberately dropped. We still iterate the stream so tool calls get
    surfaced as ``subagent_tool_call`` custom events.
    """
    if writer is None or not isinstance(payload, tuple) or len(payload) < 1:
        return 0
    chunk: Any = payload[0]
    raw_calls: Any = getattr(chunk, "tool_calls", None) or []
    if not isinstance(raw_calls, list):
        return 0
    emitted = 0
    for tc_any in raw_calls:
        if not isinstance(tc_any, dict):
            continue
        tc: dict[str, Any] = tc_any
        name = tc.get("name")
        if not name or not isinstance(name, str):
            continue
        tc_id_raw = tc.get("id")
        tc_id: str | None = tc_id_raw if isinstance(tc_id_raw, str) else None
        if tc_id and tc_id in seen_tool_call_ids:
            continue
        if tc_id:
            seen_tool_call_ids.add(tc_id)
        try:
            writer(
                {
                    "kind": "subagent_tool_call",
                    "call_id": call_id,
                    "agent_name": build.name,
                    "agent_id": build.id,
                    "tool_call_id": tc_id,
                    "tool_name": name,
                    "args": tc.get("args"),
                }
            )
            emitted += 1
        except Exception:  # pragma: no cover
            pass
    return emitted


# ---------------------------------------------------------------------------
# Transcript serialization
# ---------------------------------------------------------------------------


def _serialize_transcript(msgs: list[BaseMessage]) -> tuple[list[dict[str, Any]], bool]:
    """Project subagent messages down to the minimal shape the UI renders.

    Drops the first message — that's the supervisor-emitted ``HumanMessage``
    carrying the task, which the activity card already shows in
    ``subagent_started.task``. Keeps the order of the rest.

    Caps total message count so we don't bloat the supervisor's checkpoint;
    ``_project_message`` carries no message bodies at all. LangSmith retains
    the full record.
    """
    if not msgs:
        return [], False

    # Drop the first turn (the task prompt we just dispatched).
    body = msgs[1:] if len(msgs) > 1 else []

    truncated = False
    if len(body) > _TRANSCRIPT_MAX_MESSAGES:
        body = body[: _TRANSCRIPT_MAX_MESSAGES]
        truncated = True

    out: list[dict[str, Any]] = []
    for m in body:
        out.append(_project_message(m))
    return out, truncated


def _message_text(m: BaseMessage) -> str:
    """Flatten a message's content to plain text.

    Content is a bare string on the Chat Completions path but a list of typed
    blocks on the OpenAI Responses path (and for Anthropic thinking blocks).
    Only ``text`` blocks contribute — ``reasoning`` blocks carry a ``summary``,
    not user-facing answer text, and per ADR-0001 the panel narrates *how*,
    not *what*. ``str(content)`` on a block list would splice a Python repr
    into the answer and into downstream stage tasks, so never fall back to it.
    """
    raw_content = getattr(m, "content", "")
    if isinstance(raw_content, list):
        parts: list[str] = []
        for p in raw_content:
            if isinstance(p, str):
                parts.append(p)
            elif isinstance(p, dict) and p.get("type", "text") == "text":
                parts.append(str(p.get("text", "")))
        return "".join(parts)
    return str(raw_content) if raw_content is not None else ""


def _cap_args(args: Any) -> Any:
    """Bound a tool call's args for transport.

    The panel only ever renders an 80-char preview, but deepagents' filesystem
    tools (``write_file`` / ``edit_file``) put whole file bodies in ``args`` —
    unbounded, and cumulative in ``activity_log`` for the life of the thread.
    Oversized args degrade to a truncated JSON string, which the frontend's
    ``previewArgs`` already accepts (it handles both objects and strings).
    """
    if args is None:
        return None
    try:
        blob = json.dumps(args, ensure_ascii=False, default=str)
    except Exception:  # pragma: no cover - exotic arg types
        blob = str(args)
    if len(blob) <= _TRANSCRIPT_MAX_ARG_CHARS:
        return args
    return blob[:_TRANSCRIPT_MAX_ARG_CHARS] + "…"


def _project_message(m: BaseMessage) -> dict[str, Any]:
    """Project one subagent message down to what the Activity Panel consumes.

    **Carries no message content, by design.** The panel's only consumer of a
    transcript is ``extractToolsFromTranscript``, which reads exactly ``role``
    and ``tool_calls``. Shipping message bodies meant up to 4 KB × 120 messages
    per subagent — ~480 KB a turn, ~1 MB for a two-agent stage — accumulating in
    the cumulative ``activity_log``, re-sent on every ``values`` stream event,
    and re-parsed by the browser on every update. None of it was ever read.

    It also sat badly with ADR-0001: the panel narrates *how*, not *what*, yet
    the subagent's answer text was being carried into the panel's own data
    structure and persisted in the checkpoint. LangSmith retains the full
    record; that is where it belongs.
    """
    out: dict[str, Any] = {"role": getattr(m, "type", None) or "ai"}
    name = getattr(m, "name", None)
    if name:
        out["name"] = name
    tool_calls = getattr(m, "tool_calls", None)
    if tool_calls:
        out["tool_calls"] = [
            {
                "id": tc.get("id"),
                "name": tc.get("name"),
                "args": _cap_args(tc.get("args")),
            }
            for tc in tool_calls
        ]
    tool_call_id = getattr(m, "tool_call_id", None)
    if tool_call_id:
        out["tool_call_id"] = tool_call_id
    return out
