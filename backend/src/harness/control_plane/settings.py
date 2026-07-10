"""Per-user supervisor settings + provider/tool catalog endpoints."""

from __future__ import annotations

import os

from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from harness.control_plane._helpers import current_user_id, err, ok
from harness.db import connection, transaction
from harness.subagent_factory import invalidate_all_subagents
from harness.supervisor import invalidate_supervisor
from harness.tools.builtin import list_builtins


async def get_supervisor_settings(request: Request) -> Response:
    user_id = current_user_id(request)
    async with connection() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT user_id, supervisor_model, routing_prompt, "
                    "created_at, updated_at FROM user_supervisor_settings "
                    "WHERE user_id = :u"
                ),
                {"u": user_id},
            )
        ).mappings().first()
    if row is None:
        return err("not found", 404)
    return ok(dict(row))


async def update_supervisor_settings(request: Request) -> Response:
    user_id = current_user_id(request)
    body = await request.json()
    model = body.get("supervisor_model")
    prompt = body.get("routing_prompt")
    if not model and not prompt:
        return err("nothing to update", 400)

    sets: list[str] = []
    params: dict[str, object] = {"u": user_id}
    if model:
        sets.append("supervisor_model = :m")
        params["m"] = model
    if prompt:
        sets.append("routing_prompt = :p")
        params["p"] = prompt
    sql = text(
        f"UPDATE user_supervisor_settings SET {', '.join(sets)} "
        "WHERE user_id = :u RETURNING *"
    )
    async with transaction() as conn:
        row = (await conn.execute(sql, params)).mappings().first()
    if row is None:
        return err("not found", 404)
    invalidate_supervisor(user_id)
    return ok(dict(row))


async def list_providers(request: Request) -> Response:
    """Static catalog. Filter by which env vars are set so the UI can mark
    providers as 'configured' vs 'needs key'."""
    catalog = [
        {
            "id": "anthropic",
            "name": "Anthropic",
            "configured": bool(os.environ.get("ANTHROPIC_API_KEY")),
            "models": [
                "claude-haiku-4-5-20251001",
                "claude-sonnet-4-6",
                "claude-opus-4-7",
            ],
        },
        {
            "id": "openai",
            "name": "OpenAI",
            "configured": bool(os.environ.get("OPENAI_API_KEY")),
            "models": ["gpt-4o", "gpt-4o-mini", "o1", "o1-mini"],
        },
        {
            "id": "google",
            "name": "Google AI",
            "configured": bool(os.environ.get("GOOGLE_API_KEY")),
            "models": ["gemini-2.0-flash", "gemini-1.5-pro"],
        },
        {
            "id": "ollama",
            "name": "Ollama (local)",
            "configured": True,
            "models": ["llama3.2", "qwen2.5", "mistral"],
        },
    ]
    return ok(catalog)


async def list_builtin_tools(request: Request) -> Response:
    return ok(list_builtins())


async def list_prompt_templates(_request: Request) -> Response:
    async with connection() as conn:
        rows = (
            await conn.execute(
                text("SELECT key, content, version, updated_at FROM prompt_templates ORDER BY key")
            )
        ).mappings().all()
    return ok([dict(row) for row in rows])


async def update_prompt_template(request: Request) -> Response:
    key = request.path_params["key"]
    body = await request.json()
    content = str(body.get("content") or "").strip()
    if not content:
        return err("content is required", 400)
    async with transaction() as conn:
        row = (
            await conn.execute(
                text(
                    "UPDATE prompt_templates SET content = :content, version = version + 1, "
                    "updated_at = NOW() WHERE key = :key RETURNING key, content, version, updated_at"
                ),
                {"key": key, "content": content},
            )
        ).mappings().first()
        if row is not None:
            await conn.execute(
                text(
                    "INSERT INTO prompt_template_versions (key, version, content) "
                    "VALUES (:key, :version, :content)"
                ),
                dict(row),
            )
    if row is None:
        return err("prompt template not found", 404)
    invalidate_supervisor(current_user_id(request))
    invalidate_all_subagents()
    return ok(dict(row))


routes: list[Route] = [
    Route("/settings/supervisor", get_supervisor_settings, methods=["GET"]),
    Route("/settings/supervisor", update_supervisor_settings, methods=["PATCH"]),
    Route("/providers", list_providers, methods=["GET"]),
    Route("/tools/builtin", list_builtin_tools, methods=["GET"]),
    Route("/settings/prompt-templates", list_prompt_templates, methods=["GET"]),
    Route("/settings/prompt-templates/{key}", update_prompt_template, methods=["PATCH"]),
]
