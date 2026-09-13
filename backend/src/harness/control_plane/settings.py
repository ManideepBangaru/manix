"""Per-user supervisor settings + provider/tool catalog endpoints.

The provider catalog is derived from the ``models`` table (ADR-0009) — no
static list, no env-var key checks. A provider is ``configured`` when it has
an enabled model carrying an API key (ollama is always configured).
"""

from __future__ import annotations

from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from harness import model_registry
from harness.control_plane._helpers import current_user_id, err, ok
from harness.db import connection, transaction
from harness.subagent_factory import REASONING_PROVIDERS
from harness.supervisor import invalidate_supervisor
from harness.tools.builtin import list_builtins

_PROVIDER_NAMES: dict[str, str] = {
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "google": "Google AI",
    "ollama": "Ollama (local)",
}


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

    # Validate the model exists in the catalog before committing to it.
    if model:
        try:
            await model_registry.resolve(user_id, model)
        except model_registry.UnknownModelError:
            return err(f"model {model!r} is not in the catalog", 400)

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
    model_registry.invalidate(user_id)
    invalidate_supervisor(user_id)
    return ok(dict(row))


async def list_providers(request: Request) -> Response:
    """Provider catalog derived from the model table (ADR-0009).

    Each provider gets ``configured`` (has an enabled model with a key; ollama
    always true) and its enabled models. The provider owning the ``is_default``
    model is flagged ``is_default`` with ``default_model`` first, so the agent
    form can pre-select the user's install-time preference.
    """
    user_id = current_user_id(request)
    entries = await model_registry.list_models(user_id)

    by_provider: dict[str, dict[str, object]] = {}
    default_provider: str | None = None
    default_model: str | None = None
    for e in entries:
        p = by_provider.setdefault(
            e.provider,
            {
                "id": e.provider,
                "name": _PROVIDER_NAMES.get(e.provider, e.provider),
                "configured": e.provider == "ollama",
                "models": [],
            },
        )
        if e.enabled:
            models_list = p["models"]
            assert isinstance(models_list, list)
            models_list.append(e.model)
        if e.has_key or e.provider == "ollama":
            p["configured"] = True
        if e.is_default:
            default_provider = e.provider
            default_model = e.model

    catalog = list(by_provider.values())
    for entry in catalog:
        entry["is_default"] = entry["id"] == default_provider
        # Whether extended thinking can be switched on for agents on this
        # provider. Read from `subagent_factory` rather than restated, so the
        # form can never offer a toggle the dispatch would ignore (ADR-0015).
        entry["supports_reasoning"] = entry["id"] in REASONING_PROVIDERS
        if entry["is_default"] and default_model:
            entry["default_model"] = default_model
            models_list = entry["models"]
            assert isinstance(models_list, list)
            entry["models"] = [default_model] + [m for m in models_list if m != default_model]
    return ok(catalog)


async def list_builtin_tools(request: Request) -> Response:
    return ok(list_builtins())


routes: list[Route] = [
    Route("/settings/supervisor", get_supervisor_settings, methods=["GET"]),
    Route("/settings/supervisor", update_supervisor_settings, methods=["PATCH"]),
    Route("/providers", list_providers, methods=["GET"]),
    Route("/tools/builtin", list_builtin_tools, methods=["GET"]),
]
