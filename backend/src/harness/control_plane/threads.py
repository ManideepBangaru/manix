"""Thread helpers — list owner's threads, fork from a checkpoint.

Note: standard thread CRUD (create, run, stream, delete) is provided by
LangGraph Server's auto-generated SDK endpoints. These custom routes only
add the harness-specific bits: scoping by owner and the time-travel fork.
"""

from __future__ import annotations

from langchain.chat_models import init_chat_model
from langgraph_runtime.database import connect
from langgraph_runtime.ops import Threads
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from harness.control_plane._helpers import current_user_id, err, ok
from harness.logging_setup import get_logger

log = get_logger(__name__)

_TITLE_SYSTEM = (
    "You generate short, descriptive titles for chat threads. "
    "Given the user's first message, reply with a 3-6 word title — "
    "no quotes, no trailing punctuation, no preamble. "
    "Use Title Case."
)


def _title_model():
    """Pick a small/cheap model based on which provider key is available.

    Prefers Anthropic Haiku (per CLAUDE.md), falls back to OpenAI mini, then
    Google. Caller wraps in try/except so an unavailable provider triggers
    the heuristic fallback.
    """
    import os
    if os.environ.get("ANTHROPIC_API_KEY"):
        return init_chat_model(model="claude-haiku-4-5-20251001", model_provider="anthropic")
    if os.environ.get("OPENAI_API_KEY"):
        return init_chat_model(model="gpt-4.1-mini", model_provider="openai")
    if os.environ.get("GOOGLE_API_KEY"):
        return init_chat_model(model="gemini-2.0-flash", model_provider="google_genai")
    raise RuntimeError("no LLM provider key configured for title generation")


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
    # Threads live in the LangGraph runtime store (inmem for `langgraph dev`,
    # Postgres for prod). Use the runtime ops API rather than raw SQL — there
    # is no `thread` table in our app DB.
    #
    # Solo-mode posture: include threads tagged with `owner_id` plus any
    # legacy/untagged threads. When real auth lands, tighten the filter to
    # require `owner_id` match.
    async with connect() as conn:
        threads_iter, _ = await Threads.search(
            conn,
            metadata=None,
            values=None,
            status=None,
            limit=200,
            offset=0,
            sort_by="updated_at",
            sort_order="DESC",
        )
        raw = [t async for t in threads_iter] if hasattr(threads_iter, "__aiter__") else list(threads_iter)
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
    """Return checkpoint history for one thread — drives the time-travel rail.

    Reads from the LangGraph runtime's own checkpointer (inmem in `langgraph dev`,
    Postgres in deployed mode) — the platform injects this at request time and
    ignores any checkpointer baked into the graph factory.
    """
    thread_id = request.path_params["thread_id"]
    config = {"configurable": {"thread_id": thread_id}}
    snapshots = []
    async with connect() as conn:
        states = await Threads.State.list(conn, config=config, limit=200)
    for state in states:
        cfg = getattr(state, "config", None) or {}
        configurable = cfg.get("configurable", {}) if isinstance(cfg, dict) else {}
        values = getattr(state, "values", {}) or {}
        messages = values.get("messages", []) if isinstance(values, dict) else []
        created_at = getattr(state, "created_at", None)
        snapshots.append(
            {
                "checkpoint_id": configurable.get("checkpoint_id"),
                "messages": [_msg_payload(m) for m in messages],
                "created_at": (
                    created_at.isoformat() if hasattr(created_at, "isoformat") else created_at
                ),
                "next": list(getattr(state, "next", ()) or ()),
            }
        )
    return ok(snapshots)


async def fork_thread(request: Request) -> Response:
    """Fork from a past supervisor checkpoint into a fresh thread.

    Implementation note: forking-at-checkpoint goes through the standard
    LangGraph SDK on the frontend (``client.runs.stream`` with a ``checkpoint``
    payload + ``if_not_exists="create"``). This route only carves out a new
    thread id and echoes the fork pointer so the UI can route to it.
    """
    src_thread = request.path_params["thread_id"]
    body = await request.json()
    checkpoint_id = body.get("checkpoint_id")
    if not checkpoint_id:
        return err("checkpoint_id required", 400)

    from uuid import uuid4
    user_id = current_user_id(request)
    new_thread_id = str(uuid4())
    return ok(
        {
            "thread_id": new_thread_id,
            "forked_from": src_thread,
            "checkpoint_id": checkpoint_id,
            "owner_id": user_id,
        },
        201,
    )


async def title_thread(request: Request) -> Response:
    """Generate a short LLM-derived title and write it to thread metadata."""
    thread_id = request.path_params["thread_id"]
    body = await request.json()
    message = (body or {}).get("message", "").strip()
    if not message:
        return err("message required", 400)

    snippet = message[:600]
    try:
        model = _title_model()
        result = await model.ainvoke(
            [
                {"role": "system", "content": _TITLE_SYSTEM},
                {"role": "user", "content": snippet},
            ]
        )
        raw = (getattr(result, "content", "") or "").strip()
        if isinstance(raw, list):
            raw = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in raw)
        title = raw.strip().strip('"').strip("'")[:80] or snippet[:60]
    except Exception as e:  # noqa: BLE001
        log.warning("thread.title.fallback", error=str(e))
        title = snippet.splitlines()[0][:60]

    async with connect() as conn:
        await Threads.patch(conn, thread_id, metadata={"title": title})
    return ok({"thread_id": thread_id, "title": title})


routes: list[Route] = [
    Route("/harness/threads", list_threads, methods=["GET"]),
    Route("/harness/threads/{thread_id}/history", thread_history, methods=["GET"]),
    Route("/harness/threads/{thread_id}/fork", fork_thread, methods=["POST"]),
    Route("/harness/threads/{thread_id}/title", title_thread, methods=["POST"]),
]
