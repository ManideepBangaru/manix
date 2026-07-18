"""Provider catalog + model construction, sourced from the ``models`` table.

This is the single place where the app decides *which provider* a model
belongs to and *which API key* to use — a DB lookup, never a name-prefix
heuristic (ADR-0009). It is also the only place our provider ids
(anthropic/openai/google/ollama) are mapped to LangChain's ``model_provider``
strings and per-provider key kwargs.

API keys are decrypted on demand and passed *explicitly* to
``init_chat_model(api_key=...)`` — never written into ``os.environ`` (process
env mutation is global, racy under async, and leaks into subprocesses/traces).
"""

from __future__ import annotations

import time
from typing import Any

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, SecretStr
from sqlalchemy import text

from harness.crypto import decrypt
from harness.db import connection
from harness.logging_setup import get_logger

log = get_logger(__name__)

_TTL_SECONDS = 60.0

# Our provider id -> LangChain init_chat_model ``model_provider`` string.
_LANGCHAIN_PROVIDER: dict[str, str] = {
    "anthropic": "anthropic",
    "openai": "openai",
    "google": "google_genai",
    "ollama": "ollama",
}

# Our provider id -> the kwarg init_chat_model wants the API key under.
_KEY_KWARG: dict[str, str] = {
    "google": "google_api_key",
}
_DEFAULT_KEY_KWARG = "api_key"

# Default context window for Ollama models. Ollama ignores a model's trained
# context and defaults ``num_ctx`` to a small value (commonly 4096) unless told
# otherwise — and ``num_ctx`` is *input + output combined*. Our subagents are
# deepagents with a large system prompt (planning, virtual filesystem,
# sub-subagents, skills, ask_user instructions, plus the agent persona); at 4096
# the prompt crowds out generation and a tool-result turn can even truncate the
# system prompt off the front, so the model reverts to a generic reply. 16384
# fits the prompt with room for a real answer while staying modest on VRAM. A
# per-agent ``model_params`` value overrides this (``setdefault`` below).
_OLLAMA_DEFAULT_NUM_CTX = 16384


class ModelEntry(BaseModel):
    id: str
    provider: str
    model: str
    enabled: bool
    is_default: bool
    has_key: bool


class ResolvedModel(BaseModel):
    provider: str
    model: str
    api_key: SecretStr | None = None
    deployment: str | None = None
    base_url: str | None = None


class UnknownModelError(LookupError):
    """Raised when a model name has no enabled row in the catalog."""


# ---------------------------------------------------------------------------
# Row cache (per owner)
# ---------------------------------------------------------------------------

_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}


async def _load_rows(owner_id: str) -> list[dict[str, Any]]:
    now = time.time()
    hit = _cache.get(owner_id)
    if hit and hit[0] > now:
        return hit[1]
    async with connection() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT id::text AS id, provider, model, api_key_encrypted, "
                    "enabled, is_default, deployment, base_url, updated_at "
                    "FROM models WHERE owner_id = :u ORDER BY updated_at DESC"
                ),
                {"u": owner_id},
            )
        ).mappings().all()
    data = [dict(r) for r in rows]
    _cache[owner_id] = (now + _TTL_SECONDS, data)
    return data


def invalidate(owner_id: str | None = None) -> None:
    if owner_id is None:
        _cache.clear()
    else:
        _cache.pop(owner_id, None)


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------


async def list_models(owner_id: str) -> list[ModelEntry]:
    rows = await _load_rows(owner_id)
    return [
        ModelEntry(
            id=r["id"],
            provider=r["provider"],
            model=r["model"],
            enabled=r["enabled"],
            is_default=r["is_default"],
            has_key=bool(r["api_key_encrypted"]),
        )
        for r in rows
    ]


async def resolve(owner_id: str, model: str) -> ResolvedModel:
    """Provider + decrypted key for a model name. Newest enabled row wins."""
    rows = await _load_rows(owner_id)
    matches = [r for r in rows if r["model"] == model and r["enabled"]]
    if not matches:
        raise UnknownModelError(
            f"model {model!r} is not in the catalog for owner {owner_id!r} — "
            "add it via /settings or run scripts/setup.sh"
        )
    row = matches[0]  # rows are ordered updated_at DESC
    enc = row["api_key_encrypted"]
    key = SecretStr(decrypt(enc)) if enc else None
    return ResolvedModel(
        provider=row["provider"],
        model=model,
        api_key=key,
        deployment=row.get("deployment"),
        base_url=row.get("base_url"),
    )


async def is_enabled(owner_id: str, provider: str, model: str) -> bool:
    """True iff an enabled row exists for this exact (provider, model)."""
    rows = await _load_rows(owner_id)
    return any(
        r["provider"] == provider and r["model"] == model and r["enabled"] for r in rows
    )


async def _enabled_row(owner_id: str, provider: str, model: str) -> dict[str, Any] | None:
    """Newest enabled row for an exact (provider, model), or None."""
    rows = await _load_rows(owner_id)
    for r in rows:  # ordered updated_at DESC
        if r["provider"] == provider and r["model"] == model and r["enabled"]:
            return r
    return None


async def provider_api_key(owner_id: str, provider: str) -> SecretStr | None:
    """Newest enabled key for a provider (agent_configs store provider+model)."""
    rows = await _load_rows(owner_id)
    keyed = [
        r
        for r in rows
        if r["provider"] == provider and r["enabled"] and r["api_key_encrypted"]
    ]
    if not keyed:
        return None
    return SecretStr(decrypt(keyed[0]["api_key_encrypted"]))


async def default_provider_and_model(owner_id: str) -> tuple[str, str]:
    """The install-time default (provider, model). Falls back to newest enabled."""
    rows = await _load_rows(owner_id)
    defaults = [r for r in rows if r["is_default"]]
    if defaults:
        return defaults[0]["provider"], defaults[0]["model"]
    enabled = [r for r in rows if r["enabled"]]
    if enabled:
        return enabled[0]["provider"], enabled[0]["model"]
    raise UnknownModelError(
        f"no models configured for owner {owner_id!r} — run scripts/setup.sh"
    )


# ---------------------------------------------------------------------------
# Model construction
# ---------------------------------------------------------------------------


async def build_chat_model(
    owner_id: str,
    provider: str,
    model: str,
    params: dict[str, Any] | None = None,
) -> BaseChatModel:
    """Construct a LangChain chat model with an explicit, DB-sourced API key.

    Resolves the exact ``(provider, model)`` catalog row so per-model Ollama
    local/cloud endpoints (and a cloud bearer key) are honoured. Falls back to
    provider-level defaults when no row matches (e.g. a stale agent config).
    """
    kwargs: dict[str, Any] = dict(params or {})
    lc_provider = _LANGCHAIN_PROVIDER.get(provider, provider)
    row = await _enabled_row(owner_id, provider, model)

    if provider == "ollama":
        from harness.app_config import load_app_config
        from harness.provider_probe import OLLAMA_CLOUD_DEFAULT_URL

        deployment = (row or {}).get("deployment") or "local"
        base_url = (row or {}).get("base_url")
        if not base_url:
            base_url = (
                OLLAMA_CLOUD_DEFAULT_URL
                if deployment == "cloud"
                else (await load_app_config()).ollama_base_url
            )
        kwargs.setdefault("base_url", base_url)
        # Raise the context window off Ollama's small default so the deepagent
        # prompt + a tool exchange fit with room to generate. Per-agent
        # model_params can override (already folded into kwargs above).
        kwargs.setdefault("num_ctx", _OLLAMA_DEFAULT_NUM_CTX)
        # A cloud endpoint may require a bearer token — pass it as a header
        # (langchain-ollama forwards client_kwargs to the httpx client).
        enc = (row or {}).get("api_key_encrypted")
        if enc:
            headers = {"Authorization": f"Bearer {decrypt(enc)}"}
            client_kwargs = dict(kwargs.get("client_kwargs") or {})
            client_kwargs.setdefault("headers", headers)
            kwargs["client_kwargs"] = client_kwargs
    else:
        enc = (row or {}).get("api_key_encrypted")
        key = SecretStr(decrypt(enc)) if enc else await provider_api_key(owner_id, provider)
        if key is not None:
            kwargs.setdefault(_KEY_KWARG.get(provider, _DEFAULT_KEY_KWARG), key.get_secret_value())

    return init_chat_model(model=model, model_provider=lc_provider, **kwargs)


async def build_model_for(owner_id: str, model: str, params: dict[str, Any] | None = None) -> BaseChatModel:
    """Resolve a model name's provider from the catalog, then build it."""
    resolved = await resolve(owner_id, model)
    return await build_chat_model(owner_id, resolved.provider, model, params)
