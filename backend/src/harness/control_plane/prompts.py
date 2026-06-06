"""CRUD on the prompt registry — runtime-editable agent-shaping text (ADR-0009).

Every prompt is a row in ``prompts``. A global default (``owner_id IS NULL``)
is seeded by migration; a per-owner row overrides it. These routes expose the
resolved view and let the owner save / revert overrides. Edits take effect on
the next turn with no rebuild: the prompt cache is busted via
``invalidate_prompt`` and the supervisor/subagent graph caches are busted by
the appropriate invalidation for the key's category.
"""

from __future__ import annotations

from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from harness.control_plane._helpers import current_user_id, err, ok
from harness.db import connection, transaction
from harness.logging_setup import get_logger
from harness.prompt_registry import invalidate_prompt
from harness.subagent_factory import invalidate_subagent
from harness.supervisor import invalidate_supervisor

log = get_logger(__name__)


async def _invalidate_for_key(key: str, owner_id: str) -> None:
    """Bust the caches affected by an edit to ``key`` for ``owner_id``.

    - ``supervisor.*`` / ``schema.*`` → the supervisor graph embeds these
      (router prompt + structured-output schema), so bust the supervisor cache.
    - ``tool.*`` → these are baked into each subagent's tools/instructions, so
      bust every owned subagent.
    - ``thread.*`` / ``system.*`` → fetched live per request; only the prompt
      cache needs busting.
    """
    invalidate_prompt(key, owner_id)
    if key.startswith(("supervisor.", "schema.")):
        invalidate_supervisor(owner_id)
    elif key.startswith("tool."):
        async with connection() as conn:
            rows = (
                await conn.execute(
                    text("SELECT id::text FROM agent_configs WHERE owner_id = :u"),
                    {"u": owner_id},
                )
            ).all()
        for r in rows:
            invalidate_subagent(r[0])
        invalidate_supervisor(owner_id)


async def list_prompts(request: Request) -> Response:
    """Resolved prompts for the user: global defaults with owner overrides applied."""
    user_id = current_user_id(request)
    async with connection() as conn:
        globals_ = (
            await conn.execute(
                text(
                    "SELECT key, category, description, body, editable "
                    "FROM prompts WHERE owner_id IS NULL ORDER BY category, key"
                )
            )
        ).mappings().all()
        overrides = (
            await conn.execute(
                text("SELECT key, body FROM prompts WHERE owner_id = :u"),
                {"u": user_id},
            )
        ).mappings().all()
    ov = {r["key"]: r["body"] for r in overrides}
    out = [
        {
            "key": g["key"],
            "category": g["category"],
            "description": g["description"],
            "editable": g["editable"],
            "default_body": g["body"],
            "body": ov.get(g["key"], g["body"]),
            "is_override": g["key"] in ov,
        }
        for g in globals_
    ]
    return ok(out)


async def get_prompt_route(request: Request) -> Response:
    key = request.path_params["key"]
    user_id = current_user_id(request)
    async with connection() as conn:
        g = (
            await conn.execute(
                text(
                    "SELECT key, category, description, body, editable "
                    "FROM prompts WHERE key = :k AND owner_id IS NULL"
                ),
                {"k": key},
            )
        ).mappings().first()
        if g is None:
            return err("not found", 404)
        o = (
            await conn.execute(
                text("SELECT body FROM prompts WHERE key = :k AND owner_id = :u"),
                {"k": key, "u": user_id},
            )
        ).mappings().first()
    return ok(
        {
            "key": g["key"],
            "category": g["category"],
            "description": g["description"],
            "editable": g["editable"],
            "default_body": g["body"],
            "body": o["body"] if o else g["body"],
            "is_override": o is not None,
        }
    )


async def update_prompt(request: Request) -> Response:
    """Upsert a per-owner override for ``key``."""
    key = request.path_params["key"]
    user_id = current_user_id(request)
    payload = await request.json()
    body = (payload or {}).get("body")
    if not isinstance(body, str) or not body.strip():
        return err("'body' (non-empty string) required", 400)

    async with transaction() as conn:
        g = (
            await conn.execute(
                text(
                    "SELECT category, editable FROM prompts "
                    "WHERE key = :k AND owner_id IS NULL"
                ),
                {"k": key},
            )
        ).mappings().first()
        if g is None:
            return err("unknown prompt key", 404)
        if not g["editable"]:
            return err("prompt is not editable", 403)
        await conn.execute(
            text(
                "INSERT INTO prompts (key, owner_id, body, description, category, editable) "
                "VALUES (:k, :u, :body, :desc, :cat, TRUE) "
                "ON CONFLICT (key, COALESCE(owner_id, '')) "
                "DO UPDATE SET body = EXCLUDED.body, version = prompts.version + 1"
            ),
            {
                "k": key,
                "u": user_id,
                "body": body,
                "desc": "",  # override rows don't need their own catalog blurb
                "cat": g["category"],
            },
        )
    await _invalidate_for_key(key, user_id)
    log.info("prompt.override_saved", key=key, owner=user_id)
    return ok({"key": key, "is_override": True})


async def delete_prompt(request: Request) -> Response:
    """Drop the per-owner override for ``key`` (revert to the global default)."""
    key = request.path_params["key"]
    user_id = current_user_id(request)
    async with transaction() as conn:
        result = await conn.execute(
            text("DELETE FROM prompts WHERE key = :k AND owner_id = :u"),
            {"k": key, "u": user_id},
        )
    if result.rowcount == 0:
        return err("no override to delete", 404)
    await _invalidate_for_key(key, user_id)
    log.info("prompt.override_reverted", key=key, owner=user_id)
    return ok({"key": key, "is_override": False})


routes: list[Route] = [
    Route("/prompts", list_prompts, methods=["GET"]),
    Route("/prompts/{key}", get_prompt_route, methods=["GET"]),
    Route("/prompts/{key}", update_prompt, methods=["PATCH"]),
    Route("/prompts/{key}", delete_prompt, methods=["DELETE"]),
]
