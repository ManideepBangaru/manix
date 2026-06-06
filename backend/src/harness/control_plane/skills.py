"""CRUD on skills. Postgres is the source of truth — body + assets live in the
``skills`` row (ADR-0010); there is no filesystem dependency."""

from __future__ import annotations

import json

from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from harness.control_plane._helpers import current_user_id, err, ok, parse_body
from harness.db import connection, transaction
from harness.logging_setup import get_logger
from harness.models import SkillCreate
from harness.subagent_factory import invalidate_subagent
from harness.supervisor import invalidate_supervisor

log = get_logger(__name__)


async def _invalidate_attached_agents(conn, skill_id: str) -> list[dict[str, str]]:
    """Bump version + collect owners of every agent that attaches this skill.

    The skill body is baked into the compiled deepagent at build time, so any
    change (edit OR delete) must bump those agents' versions and bust the
    caches. Returns the affected (id, owner_id) rows for cache invalidation by
    the caller (outside the transaction).
    """
    return list(
        (
            await conn.execute(
                text(
                    "UPDATE agent_configs SET version = version + 1 "
                    "WHERE id IN (SELECT agent_id FROM agent_skills "
                    "             WHERE skill_id = :s) "
                    "RETURNING id::text, owner_id"
                ),
                {"s": skill_id},
            )
        ).mappings().all()
    )


async def list_skills(request: Request) -> Response:
    user_id = current_user_id(request)
    async with connection() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT id, owner_id, name, description, version, "
                    "created_at, updated_at FROM skills "
                    "WHERE owner_id = :u ORDER BY name"
                ),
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

    async with transaction() as conn:
        row = (
            await conn.execute(
                text(
                    """
                    INSERT INTO skills (owner_id, name, description, version, body, assets)
                    VALUES (:u, :n, :d, :v, :body, CAST(:assets AS JSONB))
                    RETURNING id, owner_id, name, description, version, created_at, updated_at
                    """
                ),
                {
                    "u": user_id,
                    "n": body.name,
                    "d": body.description,
                    "v": body.version,
                    "body": body.body,
                    "assets": json.dumps(body.assets or {}),
                },
            )
        ).mappings().first()
    return ok({**dict(row), "body": body.body, "assets": body.assets}, 201)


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
    out = dict(row)
    out["assets"] = dict(out.get("assets") or {})
    return ok(out)


async def update_skill(request: Request) -> Response:
    sid = request.path_params["id"]
    user_id = current_user_id(request)
    parsed = await parse_body(request, SkillCreate)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: SkillCreate = parsed  # type: ignore[assignment]

    async with transaction() as conn:
        row = (
            await conn.execute(
                text(
                    """
                    UPDATE skills
                       SET name = :n, description = :d, version = :v,
                           body = :body, assets = CAST(:assets AS JSONB)
                     WHERE id = :id AND owner_id = :u
                     RETURNING id, owner_id, name, description, version, created_at, updated_at
                    """
                ),
                {
                    "id": sid,
                    "u": user_id,
                    "n": body.name,
                    "d": body.description,
                    "v": body.version,
                    "body": body.body,
                    "assets": json.dumps(body.assets or {}),
                },
            )
        ).mappings().first()
        if row is None:
            return err("not found", 404)
        affected = await _invalidate_attached_agents(conn, sid)
    for r in affected:
        invalidate_subagent(r["id"])
        invalidate_supervisor(r["owner_id"])
    log.info(
        "skill.updated",
        skill_id=sid,
        owner=user_id,
        bumped_agents=[r["id"] for r in affected],
    )
    return ok({**dict(row), "body": body.body, "assets": body.assets})


async def delete_skill(request: Request) -> Response:
    sid = request.path_params["id"]
    user_id = current_user_id(request)
    async with transaction() as conn:
        # Verify ownership first so we don't bump agents for a skill we won't delete.
        owned = (
            await conn.execute(
                text("SELECT 1 FROM skills WHERE id = :id AND owner_id = :u"),
                {"id": sid, "u": user_id},
            )
        ).first()
        if owned is None:
            return err("not found", 404)
        # Bump/collect attached agents BEFORE the delete cascades agent_skills,
        # so a deleted skill never lingers in a cached graph and then crashes on
        # rebuild (the v1 bug this fixes — delete used to skip invalidation).
        affected = await _invalidate_attached_agents(conn, sid)
        await conn.execute(
            text("DELETE FROM skills WHERE id = :id AND owner_id = :u"),
            {"id": sid, "u": user_id},
        )
    for r in affected:
        invalidate_subagent(r["id"])
        invalidate_supervisor(r["owner_id"])
    log.info(
        "skill.deleted",
        skill_id=sid,
        owner=user_id,
        bumped_agents=[r["id"] for r in affected],
    )
    return ok({"deleted": sid})


routes: list[Route] = [
    Route("/skills", list_skills, methods=["GET"]),
    Route("/skills", create_skill, methods=["POST"]),
    Route("/skills/{id}", get_skill, methods=["GET"]),
    Route("/skills/{id}", update_skill, methods=["PATCH"]),
    Route("/skills/{id}", delete_skill, methods=["DELETE"]),
]
