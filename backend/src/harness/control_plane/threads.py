"""Thread helpers — list owner's threads, fork from a checkpoint.

Note: standard thread CRUD (create, run, stream, delete) is provided by
LangGraph Server's auto-generated SDK endpoints. These custom routes only
add the harness-specific bits: scoping by owner, time-travel history, and
LLM-titled threads.

Implementation: we talk to the LangGraph Server via the official
``langgraph_sdk`` async client over HTTP loopback. The licensed
``langchain/langgraph-api`` postgres runtime does not expose a Python
``Threads`` ops class — thread state lives behind a Go gRPC core — so the
SDK is the supported surface. Same code works against ``langgraph dev``
(in-mem) and the production postgres image.
"""

from __future__ import annotations

from typing import Any, cast
from uuid import UUID

from sqlalchemy import bindparam, text
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from harness import model_registry
from harness.app_config import current_app_config
from harness.control_plane._helpers import current_user_id, err, ok
from harness.db import connection
from harness.lg_client import client as lg_client
from harness.logging_setup import get_logger
from harness.model_registry import UnknownModelError

log = get_logger(__name__)

_TITLE_SYSTEM = (
    "You generate short, descriptive titles for chat threads. "
    "Given the user's first message, reply with a 3-6 word title — "
    "no quotes, no trailing punctuation, no preamble. "
    "Use Title Case."
)


# Moved to ``harness.lg_client`` so the subagent dispatch can share one client
# (it needs the same thread-metadata API for the lock-config snapshot).
_client = lg_client

# Fields the sidebar actually consumes (`ThreadSummary` in
# frontend/lib/control-plane.ts is exactly these four; the UI reads only
# `thread_id` and `metadata.title`).
#
# Without an explicit select, `threads.search` returns every column — including
# `values`, i.e. the full message history AND the cumulative `activity_log` of
# every thread it returns. At limit=200 that was an 886 KB response for a
# *sidebar*, refetched on load, after each new thread, and after each title
# write. It grows with every thread and every turn, forever.
_LIST_SELECT = ["thread_id", "created_at", "updated_at", "metadata"]


async def _title_model():
    """Build the model used to title threads, from the DB catalog (ADR-0009).

    Prefers the owner's supervisor model (the one already known to work), then
    falls back to the catalog default. Raises UnknownModelError if nothing is
    configured; the caller wraps in try/except and falls back to a snippet.
    """
    owner = current_app_config().owner_id
    async with connection() as conn:
        sm = (
            await conn.execute(
                text(
                    "SELECT supervisor_model FROM user_supervisor_settings "
                    "WHERE user_id = :u"
                ),
                {"u": owner},
            )
        ).scalar_one_or_none()
    if sm:
        try:
            return await model_registry.build_model_for(owner, sm)
        except UnknownModelError:
            pass
    provider, model = await model_registry.default_provider_and_model(owner)
    return await model_registry.build_chat_model(owner, provider, model)


def _serialize_thread(t: dict) -> dict:
    out: dict = {}
    for k, v in t.items():
        if hasattr(v, "isoformat"):
            out[k] = v.isoformat()
        elif hasattr(v, "hex") and not isinstance(v, (bytes, bytearray)):
            out[k] = str(v)
        else:
            out[k] = v
    return out


async def list_threads(request: Request) -> Response:
    user_id = current_user_id(request)
    # Solo-mode posture: include threads tagged with `owner_id` plus any
    # legacy/untagged threads. When real auth lands, tighten the filter to
    # require `owner_id` match (or push it into metadata= on the search).
    raw = await _client().threads.search(
        metadata=None,
        status=None,
        limit=200,
        offset=0,
        sort_by="updated_at",
        sort_order="desc",
        select=_LIST_SELECT,
    )
    visible = [
        t for t in raw
        if (t.get("metadata") or {}).get("owner_id") in (None, user_id)
    ]
    return ok([_serialize_thread(t) for t in visible])


def _msg_payload(m: object) -> dict:
    if isinstance(m, dict):
        return {"type": m.get("type", "unknown"), "content": m.get("content", "")}
    return {"type": getattr(m, "type", "unknown"), "content": getattr(m, "content", "")}


async def thread_history(request: Request) -> Response:
    """Return checkpoint history for one thread — drives the time-travel rail."""
    thread_id = request.path_params["thread_id"]
    states = await _client().threads.get_history(thread_id=thread_id, limit=200)

    snapshots: list[dict] = []
    for state in states:
        # SDK returns dicts. Newer servers expose checkpoint_id at the top
        # level; older ones nest it under config.configurable. Handle both.
        cfg = state.get("config") or {}
        configurable = cfg.get("configurable") or {} if isinstance(cfg, dict) else {}
        checkpoint_id = state.get("checkpoint_id") or configurable.get("checkpoint_id")
        values = state.get("values") or {}
        messages = values.get("messages", []) if isinstance(values, dict) else []
        created_at = state.get("created_at")
        snapshots.append(
            {
                "checkpoint_id": checkpoint_id,
                "messages": [_msg_payload(m) for m in messages],
                "created_at": (
                    created_at.isoformat() if hasattr(created_at, "isoformat") else created_at
                ),
                "next": list(state.get("next") or ()),
            }
        )
    return ok(snapshots)


async def _get_thread_or_none(thread_id: str | UUID) -> dict | None:
    try:
        return await _client().threads.get(str(thread_id))
    except Exception as e:  # noqa: BLE001
        # SDK raises httpx.HTTPStatusError on 404; treat any fetch failure as
        # "not found" for the caller's purposes (delete cascade tolerates it).
        log.debug("thread.get.miss", thread_id=str(thread_id), error=str(e))
        return None


async def delete_thread(request: Request) -> Response:
    """Delete a thread and cascade to every descendant branch.

    A descendant is any thread whose ``metadata.parent_thread_id`` eventually
    chains back to this one. We BFS through the parent_thread_id metadata
    pointer and delete leaves first.
    """
    raw_id = request.path_params["thread_id"]
    user_id = current_user_id(request)
    try:
        root_uuid = UUID(raw_id)
    except ValueError:
        return err("invalid thread_id", 400)

    client = _client()

    root = await _get_thread_or_none(root_uuid)
    if root is None:
        return err("not found", 404)
    owner = (root.get("metadata") or {}).get("owner_id")
    if owner not in (None, user_id):
        return err("forbidden", 403)

    # BFS all descendants via metadata.parent_thread_id.
    to_visit: list[UUID] = [root_uuid]
    all_ids: list[UUID] = []
    seen: set[UUID] = set()
    while to_visit:
        current = to_visit.pop()
        if current in seen:
            continue
        seen.add(current)
        all_ids.append(current)
        children = await client.threads.search(
            metadata={"parent_thread_id": str(current)},
            status=None,
            limit=500,
            offset=0,
            sort_by="created_at",
            sort_order="asc",
            select=["thread_id"],  # BFS only follows ids
        )
        for child in children:
            cid_raw = child.get("thread_id")
            if not cid_raw:
                continue
            try:
                cid = cid_raw if isinstance(cid_raw, UUID) else UUID(str(cid_raw))
            except ValueError:
                continue
            if cid not in seen:
                to_visit.append(cid)

    # Delete leaves first (reverse BFS order).
    for tid in reversed(all_ids):
        try:
            await client.threads.delete(str(tid))
        except Exception as e:  # noqa: BLE001
            log.warning("thread.delete.failed", thread_id=str(tid), error=str(e))

    return ok({
        "deleted": str(root_uuid),
        "cascaded": [str(t) for t in all_ids[1:]],
    })


async def title_thread(request: Request) -> Response:
    """Generate a short LLM-derived title and write it to thread metadata."""
    thread_id = request.path_params["thread_id"]
    body = await request.json()
    message = (body or {}).get("message", "").strip()
    if not message:
        return err("message required", 400)

    snippet = message[:600]
    try:
        model = await _title_model()
        result = await model.ainvoke(
            [
                {"role": "system", "content": _TITLE_SYSTEM},
                {"role": "user", "content": snippet},
            ]
        )
        # Block-list content (OpenAI Responses path, Anthropic thinking) must
        # be flattened *before* any string op — `.strip()` on a list threw,
        # and the broad except below silently downgraded every title to the
        # raw snippet.
        raw: Any = getattr(result, "content", "") or ""
        if isinstance(raw, list):
            raw = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in raw)
        title = str(raw).strip().strip('"').strip("'")[:80] or snippet[:60]
    except Exception as e:  # noqa: BLE001
        log.warning("thread.title.fallback", error=str(e))
        title = snippet.splitlines()[0][:60]

    try:
        UUID(thread_id)
    except ValueError:
        return err("invalid thread_id", 400)

    # Merge with existing metadata — ``threads.update`` replaces the metadata
    # column wholesale, so sending only {"title": ...} would wipe owner_id and
    # any branch pointers (parent_thread_id / parent_message_id).
    existing = await _get_thread_or_none(thread_id)
    if existing is None:
        return err("not found", 404)
    existing_meta = (existing.get("metadata") or {})
    merged = {**existing_meta, "title": title}
    await _client().threads.update(thread_id, metadata=merged)
    return ok({"thread_id": thread_id, "title": title})


async def thread_agent_versions(request: Request) -> Response:
    """Compare each agent's snapshotted version on this thread against the
    current ``agent_configs.version``.

    Drives the "this agent has been updated since this chat started" banner:
    skill/MCP/config edits bump the agent version, but lock-config-per-thread
    keeps in-flight threads pinned to their snapshot. The UI uses the drift
    to nudge the user to start a fresh chat.
    """
    thread_id = request.path_params["thread_id"]
    user_id = current_user_id(request)
    try:
        UUID(thread_id)
    except ValueError:
        return err("invalid thread_id", 400)

    t = await _get_thread_or_none(thread_id)
    if t is None:
        return err("not found", 404)
    meta: dict[str, Any] = t.get("metadata") or {}
    owner = meta.get("owner_id")
    if owner not in (None, user_id):
        return err("forbidden", 403)

    raw_snapshotted = meta.get("agent_versions") or {}
    if not isinstance(raw_snapshotted, dict) or not raw_snapshotted:
        return ok({"stale": False, "stale_agents": []})
    snapshotted = cast(dict[str, Any], raw_snapshotted)

    agent_ids = [str(k) for k in snapshotted.keys()]
    stmt = text(
        "SELECT id::text AS id, name, version "
        "FROM agent_configs WHERE id::text IN :ids"
    ).bindparams(bindparam("ids", expanding=True))
    async with connection() as conn:
        rows = (await conn.execute(stmt, {"ids": agent_ids})).mappings().all()
    by_id = {r["id"]: r for r in rows}

    stale: list[dict[str, Any]] = []
    for aid, snap in snapshotted.items():
        row = by_id.get(str(aid))
        if row is None:
            continue
        try:
            snap_int = int(snap)
        except (TypeError, ValueError):
            continue
        if int(row["version"]) > snap_int:
            stale.append(
                {
                    "agent_id": str(aid),
                    "name": row["name"],
                    "snapshotted_version": snap_int,
                    "current_version": int(row["version"]),
                }
            )
    return ok({"stale": bool(stale), "stale_agents": stale})


routes: list[Route] = [
    Route("/harness/threads", list_threads, methods=["GET"]),
    Route("/harness/threads/{thread_id}", delete_thread, methods=["DELETE"]),
    Route("/harness/threads/{thread_id}/history", thread_history, methods=["GET"]),
    Route("/harness/threads/{thread_id}/title", title_thread, methods=["POST"]),
    Route(
        "/harness/threads/{thread_id}/agent_versions",
        thread_agent_versions,
        methods=["GET"],
    ),
]
