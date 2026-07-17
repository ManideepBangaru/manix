"""CRUD on skills. Storage is DB-only (ADR-0011): body + assets are rows."""

from __future__ import annotations

from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from harness.control_plane._helpers import current_user_id, err, ok, parse_body
from harness.db import connection, transaction
from harness.logging_setup import get_logger
from harness.models import SkillCreate, SkillUpdate
from harness.subagent_factory import invalidate_subagent
from harness.supervisor import invalidate_supervisor

log = get_logger(__name__)

_MAX_ASSET_BYTES = 1_000_000  # 1 MB per asset (text-only; binary deferred)

# Columns returned for list/summary views — deliberately omit `body` so the
# list endpoint stays light now that the body lives in the table.
_SUMMARY_COLS = "id, owner_id, name, description, version, created_at, updated_at"


def _too_large(assets: dict[str, str]) -> str | None:
    for path, content in assets.items():
        if len(content.encode("utf-8")) > _MAX_ASSET_BYTES:
            return path
    return None


async def _insert_assets(conn, skill_id: str, assets: dict[str, str]) -> None:
    for path, content in assets.items():
        await conn.execute(
            text(
                "INSERT INTO skill_assets (skill_id, path, content) "
                "VALUES (:s, :p, :c)"
            ),
            {"s": skill_id, "p": path, "c": content},
        )


async def list_skills(request: Request) -> Response:
    user_id = current_user_id(request)
    async with connection() as conn:
        rows = (
            await conn.execute(
                text(f"SELECT {_SUMMARY_COLS} FROM skills WHERE owner_id = :u ORDER BY name"),
                {"u": user_id},
            )
        ).mappings().all()
    return ok([dict(r) for r in rows])


async def create_skill(request: Request) -> Response:
    parsed = await parse_body(request, SkillCreate)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: SkillCreate = parsed  # type: ignore[assignment]
    user_id = current_user_id(request)

    oversized = _too_large(body.assets)
    if oversized:
        return err(f"asset {oversized!r} exceeds {_MAX_ASSET_BYTES} bytes", 413)

    async with transaction() as conn:
        row = (
            await conn.execute(
                text(
                    "INSERT INTO skills (owner_id, name, description, version, body) "
                    "VALUES (:u, :n, :d, :v, :b) RETURNING *"
                ),
                {
                    "u": user_id,
                    "n": body.name,
                    "d": body.description,
                    "v": body.version,
                    "b": body.body,
                },
            )
        ).mappings().first()
        await _insert_assets(conn, str(row["id"]), body.assets)
    return ok({**dict(row), "assets": body.assets}, 201)


async def get_skill(request: Request) -> Response:
    sid = request.path_params["id"]
    user_id = current_user_id(request)
    async with connection() as conn:
        row = (
            await conn.execute(
                text("SELECT * FROM skills WHERE id = :id AND owner_id = :u"),
                {"id": sid, "u": user_id},
            )
        ).mappings().first()
        if row is None:
            return err("not found", 404)
        assets = (
            await conn.execute(
                text("SELECT path, content FROM skill_assets WHERE skill_id = :id"),
                {"id": sid},
            )
        ).mappings().all()
    return ok({**dict(row), "assets": {a["path"]: a["content"] for a in assets}})


async def update_skill(request: Request) -> Response:
    sid = request.path_params["id"]
    user_id = current_user_id(request)
    parsed = await parse_body(request, SkillUpdate)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: SkillUpdate = parsed  # type: ignore[assignment]

    if body.assets is not None:
        oversized = _too_large(body.assets)
        if oversized:
            return err(f"asset {oversized!r} exceeds {_MAX_ASSET_BYTES} bytes", 413)

    async with transaction() as conn:
        row = (
            await conn.execute(
                text(
                    "UPDATE skills SET name = :n, description = :d, version = :v, body = :b "
                    "WHERE id = :id AND owner_id = :u RETURNING *"
                ),
                {
                    "id": sid,
                    "u": user_id,
                    "n": body.name,
                    "d": body.description,
                    "v": body.version,
                    "b": body.body,
                },
            )
        ).mappings().first()
        if row is None:
            return err("not found", 404)

        # assets=None → leave untouched (body-only save); a dict → full replace.
        if body.assets is not None:
            await conn.execute(
                text("DELETE FROM skill_assets WHERE skill_id = :id"),
                {"id": sid},
            )
            await _insert_assets(conn, sid, body.assets)

        # Skill body is baked into the compiled deepagent system prompt at
        # build time, so every agent that attaches this skill must bump its
        # version. The bump invalidates the subagent factory cache on next
        # build_subagent() and signals lock-config-per-thread drift to any
        # in-flight thread so the UI can prompt for a fresh chat.
        affected = (
            await conn.execute(
                text(
                    "UPDATE agent_configs SET version = version + 1 "
                    "WHERE id IN (SELECT agent_id FROM agent_skills "
                    "             WHERE skill_id = :s) "
                    "RETURNING id::text, owner_id"
                ),
                {"s": sid},
            )
        ).mappings().all()
    for r in affected:
        invalidate_subagent(r["id"])
        invalidate_supervisor(r["owner_id"])
    log.info(
        "skill.updated",
        skill_id=sid,
        owner=user_id,
        bumped_agents=[r["id"] for r in affected],
    )
    return ok(dict(row))


async def delete_skill(request: Request) -> Response:
    sid = request.path_params["id"]
    user_id = current_user_id(request)
    async with transaction() as conn:
        result = await conn.execute(
            text("DELETE FROM skills WHERE id = :id AND owner_id = :u"),
            {"id": sid, "u": user_id},
        )
    if result.rowcount == 0:
        return err("not found", 404)
    return ok({"deleted": sid})


routes: list[Route] = [
    Route("/skills", list_skills, methods=["GET"]),
    Route("/skills", create_skill, methods=["POST"]),
    Route("/skills/{id}", get_skill, methods=["GET"]),
    Route("/skills/{id}", update_skill, methods=["PATCH"]),
    Route("/skills/{id}", delete_skill, methods=["DELETE"]),
]
