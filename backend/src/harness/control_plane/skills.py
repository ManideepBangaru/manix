"""CRUD on skills. Filesystem is the source of truth; DB is the index."""

from __future__ import annotations

import asyncio

from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from harness.config import get_settings
from harness.control_plane._helpers import current_user_id, err, ok, parse_body
from harness.db import connection, transaction
from harness.models import SkillCreate
from harness.skill_loader import delete_skill_folder, load_skill, write_skill_folder


async def list_skills(request: Request) -> Response:
    user_id = current_user_id(request)
    async with connection() as conn:
        rows = (
            await conn.execute(
                text("SELECT * FROM skills WHERE owner_id = :u ORDER BY name"),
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
                    INSERT INTO skills (owner_id, name, description, version, folder_path)
                    VALUES (:u, :n, :d, :v, :p)
                    RETURNING *
                    """
                ),
                {
                    "u": user_id,
                    "n": body.name,
                    "d": body.description,
                    "v": body.version,
                    "p": "",  # filled after we know the id
                },
            )
        ).mappings().first()
        skill_id = str(row["id"])
        folder = await asyncio.to_thread(
            write_skill_folder,
            user_id,
            skill_id,
            name=body.name,
            description=body.description,
            version=body.version,
            body=body.body,
            assets=body.assets,
        )
        await conn.execute(
            text("UPDATE skills SET folder_path = :p WHERE id = :id"),
            {"p": str(folder), "id": skill_id},
        )
    return ok({**dict(row), "folder_path": str(folder)}, 201)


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
    try:
        loaded = await asyncio.to_thread(load_skill, user_id, sid)
        return ok(
            {**dict(row), "body": loaded.body, "assets": loaded.assets}
        )
    except FileNotFoundError:
        return ok({**dict(row), "body": "", "assets": {}})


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
                       SET name = :n, description = :d, version = :v
                     WHERE id = :id AND owner_id = :u
                     RETURNING *
                    """
                ),
                {
                    "id": sid,
                    "u": user_id,
                    "n": body.name,
                    "d": body.description,
                    "v": body.version,
                },
            )
        ).mappings().first()
        if row is None:
            return err("not found", 404)
        await asyncio.to_thread(
            write_skill_folder,
            user_id,
            sid,
            name=body.name,
            description=body.description,
            version=body.version,
            body=body.body,
            assets=body.assets,
        )
    # Skills are loaded fresh on every subagent build, so no cache busting needed
    # beyond what already happens when the agent itself bumps its version.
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
    await asyncio.to_thread(delete_skill_folder, user_id, sid)
    return ok({"deleted": sid})


# Sanity touch — silence the unused-import linter if ever pruned.
_ = get_settings


routes: list[Route] = [
    Route("/skills", list_skills, methods=["GET"]),
    Route("/skills", create_skill, methods=["POST"]),
    Route("/skills/{id}", get_skill, methods=["GET"]),
    Route("/skills/{id}", update_skill, methods=["PATCH"]),
    Route("/skills/{id}", delete_skill, methods=["DELETE"]),
]
