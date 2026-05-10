"""Wrap a compiled subagent graph as a ``transfer_to_<name>`` supervisor tool.

This is the single piece of glue that lets the supervisor — a plain
``create_agent`` — delegate to deep-agent subagents while preserving
the shared-checkpointer property (so HITL ``interrupt()`` calls bubble up
through the tool call cleanly).
"""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from langgraph.config import get_config
from langsmith import tracing_context
from pydantic import BaseModel, Field

from harness.logging_setup import get_logger
from harness.subagent_factory import SubagentBuild

log = get_logger(__name__)


_SAFE = re.compile(r"[^a-zA-Z0-9_]+")


def _sanitize(name: str) -> str:
    return _SAFE.sub("_", name).strip("_")


# Process-local dedupe so we hit the thread-metadata table at most once per
# (thread, agent). Threads are bounded by user activity; the set is small.
_snapshotted: set[tuple[str, str]] = set()


async def _ensure_version_snapshot(thread_id: str, agent_id: str, current_version: int) -> int:
    """Lock-config-per-thread (best-effort v1).

    On first call for a (thread, agent) pair, write the current ``version``
    into ``thread.metadata.agent_versions[agent_id]``. On subsequent calls,
    read the snapshot back and warn if it has drifted from the live build's
    version (which means an agent edit + cache bust happened mid-thread).

    True enforcement — actually loading the snapshotted version's config —
    requires an ``agent_config_versions`` history table that does not exist
    in v1 (see DEFERRED.md "Lock-config-per-thread strict enforcement").
    Until that lands this function provides audit + observability, not a
    hard guarantee.
    """
    key = (thread_id, agent_id)
    if key in _snapshotted:
        return current_version
    try:
        from langgraph_runtime.database import connect
        from langgraph_runtime.ops import Threads

        async with connect() as conn:
            # Threads.get returns a coroutine that resolves to either an async
            # iterator or a list, depending on runtime version. Await first,
            # then defensively handle both shapes.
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
                # Don't auto-create a thread row from this audit path — some
                # runtime versions upsert on patch, which would leak a ghost
                # thread into the sidebar. Skip the snapshot; the supervisor
                # will materialise the thread on its own write.
                _snapshotted.add(key)
                return current_version
            meta = existing.get("metadata") or {}
            versions = dict(meta.get("agent_versions") or {})
            snapped = versions.get(agent_id)
            if snapped is None:
                versions[agent_id] = current_version
                # Merge: Threads.patch replaces the metadata column wholesale
                # in the runtime versions we ship against. Sending only
                # {"agent_versions": ...} would wipe title, owner_id, and any
                # branch pointers — which surfaces in the sidebar as a fresh
                # thread row appearing the moment a subagent is dispatched.
                merged_meta = {**meta, "agent_versions": versions}
                # Threads.patch returns a coroutine resolving to either an
                # async iterator or a plain value depending on runtime version.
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


class _TransferArgs(BaseModel):
    task: str = Field(
        ...,
        description=(
            "A clear, self-contained task for the subagent. Restate any context "
            "the subagent will need — it does NOT see the conversation history."
        ),
    )


def make_transfer_tool(build: SubagentBuild) -> StructuredTool:
    """Return a supervisor-side tool that hands off to ``build.graph``."""
    safe = _sanitize(build.name)
    tool_name = f"transfer_to_{safe}"
    description = (
        f"Delegate a task to the '{build.name}' subagent. "
        f"{build.description.strip() or 'No description provided.'} "
        f"Pass a single self-contained `task` string."
    )

    async def _transfer(task: str) -> str:
        # Inherit the supervisor's run config so the subagent shares thread
        # context and (via per-invocation mode) the supervisor's checkpointer.
        # Strip the parent's checkpoint_id / checkpoint_ns / checkpoint_map —
        # those key the supervisor's own checkpoints and would push the child
        # into a resume path on a foreign key, fragmenting thread state.
        parent_cfg: RunnableConfig = get_config() or {}  # type: ignore[assignment]
        parent_configurable = dict(parent_cfg.get("configurable", {}))
        thread_id = parent_configurable.get("thread_id")

        # Lock-config-per-thread: snapshot version on first turn; warn on drift.
        snapshot_version = build.version
        if thread_id:
            snapshot_version = await _ensure_version_snapshot(
                str(thread_id), build.id, build.version
            )

        configurable = {
            k: v
            for k, v in parent_configurable.items()
            if k not in ("checkpoint_id", "checkpoint_ns", "checkpoint_map")
        }
        configurable.update(
            {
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
            mode="per-invocation",
        )

        # Per-agent LangSmith project + trace tags. Subagent runs go to
        # ``harness-{owner}-{agent}`` so traces are filterable per agent;
        # tags + metadata expose ``agent_id`` / ``thread_id`` / ``is_supervisor``
        # for cross-project filtering.
        project = f"harness-{_sanitize(build.owner_id)}-{safe}"
        tags = [
            "subagent",
            f"agent:{safe}",
            f"agent_id:{build.id}",
            f"owner:{_sanitize(build.owner_id)}",
            f"version:{snapshot_version}",
        ]
        metadata: dict[str, Any] = {
            "is_supervisor": False,
            "agent_id": build.id,
            "agent_name": build.name,
            "agent_version": snapshot_version,
            "owner_id": build.owner_id,
        }
        if thread_id:
            metadata["thread_id"] = str(thread_id)
            tags.append(f"thread:{thread_id}")

        with tracing_context(project_name=project, tags=tags, metadata=metadata):
            result: dict[str, Any] = await build.graph.ainvoke(
                {"messages": [HumanMessage(content=task)]},
                config=child_cfg,
            )

        msgs = result.get("messages", [])
        if not msgs:
            return "(subagent returned no messages)"
        last = msgs[-1]
        return getattr(last, "content", str(last))

    return StructuredTool.from_function(
        coroutine=_transfer,
        name=tool_name,
        description=description,
        args_schema=_TransferArgs,
    )


