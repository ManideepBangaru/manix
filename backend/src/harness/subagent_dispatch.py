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

import re
from typing import Any
from uuid import UUID

from langchain_core.messages import BaseMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langsmith import tracing_context

from harness.logging_setup import get_logger
from harness.subagent_factory import SubagentBuild

try:  # writer is only available inside a LangGraph node context
    from langgraph.config import get_stream_writer as _get_stream_writer
except Exception:  # pragma: no cover - defensive for older langgraph
    _get_stream_writer = None  # type: ignore[assignment]

# Per-subagent-call transcript caps. We only need enough for users to see
# *how* the subagent answered; the full record lives in LangSmith.
_TRANSCRIPT_MAX_MESSAGES = 120
_TRANSCRIPT_MAX_CHARS_PER_MSG = 4000

log = get_logger(__name__)


_SAFE = re.compile(r"[^a-zA-Z0-9_]+")


def sanitize(name: str) -> str:
    return _SAFE.sub("_", name).strip("_")


# ---------------------------------------------------------------------------
# Lock-config-per-thread snapshot (moved verbatim from v1.0 subagent_as_tool)
# ---------------------------------------------------------------------------


_snapshotted: set[tuple[str, str]] = set()


async def _ensure_version_snapshot(
    thread_id: str, agent_id: str, current_version: int
) -> int:
    key = (thread_id, agent_id)
    if key in _snapshotted:
        return current_version
    try:
        from langgraph_runtime.database import connect
        from langgraph_runtime.ops import Threads

        async with connect() as conn:
            got = await Threads.get(conn, UUID(thread_id))
            existing = None
            if hasattr(got, "__aiter__"):
                async for t in got:
                    existing = t
                    break
            elif isinstance(got, list):
                existing = got[0] if got else None
            elif isinstance(got, dict):
                existing = got
            if existing is None:
                _snapshotted.add(key)
                return current_version
            meta = existing.get("metadata") or {}
            versions = dict(meta.get("agent_versions") or {})
            snapped = versions.get(agent_id)
            if snapped is None:
                versions[agent_id] = current_version
                merged_meta = {**meta, "agent_versions": versions}
                patched = await Threads.patch(
                    conn, UUID(thread_id), metadata=merged_meta
                )
                if hasattr(patched, "__aiter__"):
                    async for _ in patched:
                        break
                _snapshotted.add(key)
                return current_version
            _snapshotted.add(key)
            if int(snapped) != current_version:
                log.warning(
                    "agent.version_drift",
                    thread_id=thread_id,
                    agent_id=agent_id,
                    snapshotted=snapped,
                    current=current_version,
                    note="loading current version; history table needed for strict replay",
                )
            return int(snapped)
    except Exception as e:  # pragma: no cover - best-effort
        log.warning("agent.version_snapshot_failed", thread_id=thread_id, error=str(e))
        return current_version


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
    child_cfg: RunnableConfig = {**parent_cfg, "configurable": configurable}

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
    final_state: dict[str, Any] = {}

    with tracing_context(project_name=project, tags=tags, metadata=metadata):
        astream_iter: Any = build.graph.astream(
            {"messages": [HumanMessage(content=task)]},
            config=child_cfg,
            stream_mode=["messages", "values"],
        )
        async for event in astream_iter:
            mode: Any
            payload: Any
            mode, payload = event
            if mode == "messages":
                _emit_message_chunk(writer, payload, build, call_id, seen_tool_call_ids)
            elif mode == "values" and isinstance(payload, dict):
                # Last "values" payload wins — that's the terminal state.
                final_state = payload

    result: dict[str, Any] = final_state or {}

    msgs: list[BaseMessage] = result.get("messages", []) or []
    if not msgs:
        content = "(subagent returned no messages)"
    else:
        last = msgs[-1]
        content = getattr(last, "content", str(last))
        if not isinstance(content, str):
            content = str(content)

    transcript, truncated = _serialize_transcript(msgs)

    return {
        "agent_name": build.name,
        "agent_id": build.id,
        "content": content,
        "call_id": call_id,
        "transcript": transcript,
        "transcript_truncated": truncated,
    }


# ---------------------------------------------------------------------------
# Live-stream emission
# ---------------------------------------------------------------------------


def _chunk_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for p_any in content:  # type: ignore[reportUnknownVariableType]
            p: Any = p_any
            if isinstance(p, str):
                parts.append(p)
            elif isinstance(p, dict):
                t: Any = p.get("text")
                if isinstance(t, str):
                    parts.append(t)
        return "".join(parts)
    return ""


def _emit_message_chunk(
    writer: Any,
    payload: Any,
    build: SubagentBuild,
    call_id: str,
    seen_tool_call_ids: set[str],
) -> None:
    """Translate a (chunk, metadata) tuple from astream into custom events.

    Only emits while a writer is available (i.e. we're inside a parent node
    whose stream the user is listening to). When invoked outside that context
    we still iterate the stream — we just don't broadcast deltas.
    """
    if writer is None or not isinstance(payload, tuple) or len(payload) < 1:
        return
    chunk: Any = payload[0]
    md_raw: Any = payload[1] if len(payload) > 1 else None
    metadata: dict[str, Any] = md_raw if isinstance(md_raw, dict) else {}

    delta: str = _chunk_text(getattr(chunk, "content", ""))
    if delta:
        try:
            writer(
                {
                    "kind": "subagent_chunk",
                    "call_id": call_id,
                    "agent_name": build.name,
                    "agent_id": build.id,
                    "delta": delta,
                    "node": metadata.get("langgraph_node"),
                }
            )
        except Exception:  # pragma: no cover - writer must never break the run
            pass

    raw_calls: Any = getattr(chunk, "tool_calls", None) or []
    if not isinstance(raw_calls, list):
        return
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
        except Exception:  # pragma: no cover
            pass


# ---------------------------------------------------------------------------
# Transcript serialization
# ---------------------------------------------------------------------------


def _serialize_transcript(msgs: list[BaseMessage]) -> tuple[list[dict[str, Any]], bool]:
    """Project subagent messages down to the minimal shape the UI renders.

    Drops the first message — that's the supervisor-emitted ``HumanMessage``
    carrying the task, which the activity card already shows in
    ``subagent_started.task``. Keeps the order of the rest.

    Caps total message count and per-message content size so we don't bloat
    the supervisor's checkpoint. LangSmith retains the full record.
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


def _project_message(m: BaseMessage) -> dict[str, Any]:
    msg_type = getattr(m, "type", None) or "ai"
    raw_content = getattr(m, "content", "")
    if isinstance(raw_content, list):
        parts: list[str] = []
        for p in raw_content:
            if isinstance(p, str):
                parts.append(p)
            elif isinstance(p, dict) and "text" in p:
                parts.append(str(p.get("text", "")))
        content = "".join(parts)
    else:
        content = str(raw_content) if raw_content is not None else ""
    if len(content) > _TRANSCRIPT_MAX_CHARS_PER_MSG:
        content = content[:_TRANSCRIPT_MAX_CHARS_PER_MSG] + "\n…(truncated)"

    out: dict[str, Any] = {"role": msg_type, "content": content}
    name = getattr(m, "name", None)
    if name:
        out["name"] = name
    tool_calls = getattr(m, "tool_calls", None)
    if tool_calls:
        out["tool_calls"] = [
            {
                "id": tc.get("id"),
                "name": tc.get("name"),
                "args": tc.get("args"),
            }
            for tc in tool_calls
        ]
    tool_call_id = getattr(m, "tool_call_id", None)
    if tool_call_id:
        out["tool_call_id"] = tool_call_id
    return out
