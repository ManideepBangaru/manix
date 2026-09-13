"""CRUD on the model catalog (the ``models`` table).

The catalog is the source of truth for which providers/models are available
and their API keys (ADR-0009). API keys are write-only: they are encrypted on
write and NEVER returned in any response (only ``has_key``).
"""

from __future__ import annotations

from sqlalchemy import text
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from harness import model_registry, provider_probe
from harness.app_config import current_app_config
from harness.control_plane._helpers import current_user_id, err, ok, parse_body
from harness.crypto import encrypt
from harness.db import transaction
from harness.logging_setup import get_logger
from harness.models import (
    ModelCreate,
    ModelUpdate,
    ProviderKeyUpdate,
    ProviderModelsRequest,
    ProviderTestRequest,
)
from harness.supervisor import invalidate_supervisor

log = get_logger(__name__)


class _ModelNotFoundError(Exception):
    """Internal signal: abort (and roll back) a PATCH whose row does not exist."""


def _invalidate(user_id: str) -> None:
    model_registry.invalidate(user_id)
    invalidate_supervisor(user_id)


async def list_models(request: Request) -> Response:
    user_id = current_user_id(request)
    entries = await model_registry.list_models(user_id)
    return ok([e.model_dump() for e in entries])


async def create_model(request: Request) -> Response:
    parsed = await parse_body(request, ModelCreate)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: ModelCreate = parsed  # type: ignore[assignment]
    user_id = current_user_id(request)

    enc = encrypt(body.api_key) if body.api_key else None
    async with transaction() as conn:
        row = (
            await conn.execute(
                text(
                    "INSERT INTO models "
                    "  (owner_id, provider, model, api_key_encrypted, enabled, deployment, base_url) "
                    "VALUES (:o, :p, :m, :k, :e, :dep, :url) "
                    "ON CONFLICT (owner_id, provider, model) DO UPDATE SET "
                    "  api_key_encrypted = COALESCE(EXCLUDED.api_key_encrypted, models.api_key_encrypted), "
                    "  enabled = EXCLUDED.enabled, deployment = EXCLUDED.deployment, "
                    "  base_url = EXCLUDED.base_url, updated_at = NOW() "
                    "RETURNING id::text AS id, provider, model, enabled, is_default, "
                    "  deployment, base_url, (api_key_encrypted IS NOT NULL) AS has_key"
                ),
                {
                    "o": user_id,
                    "p": body.provider.value,
                    "m": body.model,
                    "k": enc,
                    "e": body.enabled,
                    "dep": body.deployment,
                    "url": body.base_url,
                },
            )
        ).mappings().first()
    _invalidate(user_id)
    return ok(dict(row), 201)


async def update_model(request: Request) -> Response:
    mid = request.path_params["id"]
    user_id = current_user_id(request)
    parsed = await parse_body(request, ModelUpdate)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: ModelUpdate = parsed  # type: ignore[assignment]

    sets: list[str] = []
    params: dict[str, object] = {"id": mid, "u": user_id}
    if body.enabled is not None:
        sets.append("enabled = :e")
        params["e"] = body.enabled
    if body.api_key is not None:
        sets.append("api_key_encrypted = :k")
        params["k"] = encrypt(body.api_key)
    if body.is_default is not None:
        sets.append("is_default = :d")
        params["d"] = body.is_default
    if body.deployment is not None:
        sets.append("deployment = :dep")
        params["dep"] = body.deployment
    if body.base_url is not None:
        sets.append("base_url = :url")
        params["url"] = body.base_url
    if not sets:
        return err("nothing to update", 400)

    # The not-found check MUST run inside the transaction. It used to sit after
    # the `async with`, by which point the "clear every other default" UPDATE
    # had already committed — so `PATCH /models/{unknown-id}` with
    # {"is_default": true} wiped the owner's default model and *then* 404'd,
    # leaving the install with no default at all. That breaks
    # `default_provider_and_model`, which seeding, /generate and thread titling
    # all depend on. Raising inside the block rolls the clear back with it.
    try:
        async with transaction() as conn:
            # Only one default per owner — clear the others first when setting one.
            if body.is_default:
                await conn.execute(
                    text("UPDATE models SET is_default = FALSE WHERE owner_id = :u"),
                    {"u": user_id},
                )
            row = (
                await conn.execute(
                    text(
                        f"UPDATE models SET {', '.join(sets)} "
                        "WHERE id = :id AND owner_id = :u "
                        "RETURNING id::text AS id, provider, model, enabled, is_default, "
                        "  deployment, base_url, (api_key_encrypted IS NOT NULL) AS has_key"
                    ),
                    params,
                )
            ).mappings().first()
            if row is None:
                raise _ModelNotFoundError
    except _ModelNotFoundError:
        return err("not found", 404)
    _invalidate(user_id)
    return ok(dict(row))


async def delete_model(request: Request) -> Response:
    mid = request.path_params["id"]
    user_id = current_user_id(request)
    async with transaction() as conn:
        result = await conn.execute(
            text("DELETE FROM models WHERE id = :id AND owner_id = :u"),
            {"id": mid, "u": user_id},
        )
    if result.rowcount == 0:
        return err("not found", 404)
    _invalidate(user_id)
    return ok({"deleted": mid})


async def set_provider_key(request: Request) -> Response:
    """Set/replace the API key for every model of a provider (fan-out)."""
    provider = request.path_params["provider"]
    user_id = current_user_id(request)
    parsed = await parse_body(request, ProviderKeyUpdate)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: ProviderKeyUpdate = parsed  # type: ignore[assignment]

    enc = encrypt(body.api_key)
    async with transaction() as conn:
        result = await conn.execute(
            text(
                "UPDATE models SET api_key_encrypted = :k "
                "WHERE owner_id = :u AND provider = :p"
            ),
            {"k": enc, "u": user_id, "p": provider},
        )
    _invalidate(user_id)
    return ok({"provider": provider, "updated": result.rowcount})


async def test_provider(request: Request) -> Response:
    """Live-ping a provider with the supplied (unsaved) credentials.

    The key travels browser→backend over localhost only, is used for the ping,
    and is never logged or stored (ADR-0009 / test-before-save flow).
    """
    provider = request.path_params["provider"]
    parsed = await parse_body(request, ProviderTestRequest)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: ProviderTestRequest = parsed  # type: ignore[assignment]

    result = await provider_probe.probe(
        provider,
        api_key=body.api_key,
        model=body.model,
        deployment=body.deployment,
        base_url=body.base_url,
        ollama_base_url=current_app_config().ollama_base_url,
    )
    return ok(result.model_dump())


async def available_models(request: Request) -> Response:
    """List models an endpoint reports (Ollama /api/tags). Empty ⇒ free-text."""
    provider = request.path_params["provider"]
    parsed = await parse_body(request, ProviderModelsRequest)
    if isinstance(parsed, JSONResponse):
        return parsed
    body: ProviderModelsRequest = parsed  # type: ignore[assignment]

    if provider != "ollama":
        return ok({"models": []})

    base_url = provider_probe.resolve_ollama_base(
        body.deployment, body.base_url, current_app_config().ollama_base_url
    )
    models = await provider_probe.list_ollama_models(base_url=base_url, api_key=body.api_key)
    return ok({"models": models})


routes: list[Route] = [
    Route("/models", list_models, methods=["GET"]),
    Route("/models", create_model, methods=["POST"]),
    Route("/models/{id}", update_model, methods=["PATCH"]),
    Route("/models/{id}", delete_model, methods=["DELETE"]),
    Route("/providers/{provider}/key", set_provider_key, methods=["PUT"]),
    Route("/providers/{provider}/test", test_provider, methods=["POST"]),
    Route("/providers/{provider}/available-models", available_models, methods=["POST"]),
]
