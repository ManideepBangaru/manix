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
from typing import Any, cast

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import Runnable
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

# OpenAI reasoning-model families that must talk to ``/v1/responses`` rather
# than ``/v1/chat/completions``. Chat Completions rejects function tools on
# these unless reasoning is switched off entirely
# ("Function tools with reasoning_effort are not supported for <model> in
# /v1/chat/completions"), and *every* harness model is bound to tools — the
# supervisor to its router schema, subagents to the deepagent toolset. So the
# Chat Completions path is simply unusable for them.
#
# langchain-openai carries its own (narrower) prefix list and auto-routes only
# the ``*-pro`` variants; anything newer than the installed version lands on
# Chat Completions and 400s. Hence our own list.
#
# NOTE: this is a name-prefix heuristic and will go stale the same way
# langchain's did. It is *transport*, not provider resolution, so ADR-0009 is
# not violated — but the durable fix is a catalog column on ``models`` (the
# precedent is migration 006's ``deployment``/``base_url`` for Ollama), letting
# the user pick the transport when adding the model. Follow-up, not v1.10.
#
# Scoped to the evidenced family: dotted gpt-5.x point releases (gpt-5.6-luna
# is the one that 400s in the wild) plus codex. Plain ``gpt-5`` / ``-mini`` /
# ``-nano`` and the o-series still accept tools on Chat Completions, so they
# stay on the path they already work on rather than being moved on a hunch.
_OPENAI_RESPONSES_ONLY_PREFIXES = ("gpt-5.",)


def _prefers_responses_api(model: str) -> bool:
    name = model.lower()
    return name.startswith(_OPENAI_RESPONSES_ONLY_PREFIXES) or "codex" in name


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


# Generation parameters an agent config may set. Everything else is dropped.
#
# This is an allowlist, not a blocklist, because the sink is
# ``init_chat_model(**kwargs)`` and the dangerous keys are the ones that
# redirect *where the request goes*: ``base_url`` sends the decrypted provider
# key to an arbitrary host, and ``api_key``/``default_headers``/``http_client``
# are equally transport-shaping. A blocklist would need updating every time
# LangChain adds a constructor kwarg; this fails closed instead.
#
# Reachable from ``POST /agents/test`` with no DB write, so a request body alone
# used to be enough to exfiltrate a key.
_ALLOWED_MODEL_PARAMS = frozenset(
    {
        # cross-provider generation controls
        "temperature",
        "max_tokens",
        "max_output_tokens",
        "top_p",
        "top_k",
        "frequency_penalty",
        "presence_penalty",
        "seed",
        "stop",
        "stop_sequences",
        "max_retries",
        "timeout",
        # anthropic extended thinking
        "thinking",
        # openai reasoning + transport-shape the registry itself also sets
        "reasoning_effort",
        "use_responses_api",
        # ollama
        "num_ctx",
        "num_predict",
        "repeat_penalty",
        "mirostat",
        "mirostat_eta",
        "mirostat_tau",
    }
)


def sanitize_model_params(
    params: dict[str, Any] | None, *, provider: str, model: str
) -> dict[str, Any]:
    """Drop any model_param that is not a known generation control.

    Returns a new dict; logs (without values) whatever it removed so a user
    whose setting silently stopped applying can find out why.
    """
    if not params:
        return {}
    kept = {k: v for k, v in params.items() if k in _ALLOWED_MODEL_PARAMS}
    dropped = sorted(set(params) - set(kept))
    if dropped:
        log.warning(
            "model_params.rejected",
            provider=provider,
            model=model,
            dropped=dropped,
            note="not a generation parameter; transport keys cannot be set per-agent",
        )
    return kept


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
    kwargs: dict[str, Any] = sanitize_model_params(params, provider=provider, model=model)
    lc_provider = _LANGCHAIN_PROVIDER.get(provider, provider)
    row = await _enabled_row(owner_id, provider, model)
    if row is None:
        # ADR-0009 calls the catalog "hard-enforced", but enforcement was
        # write-time only: agent create/edit and the test panel checked
        # `is_enabled`, and nothing checked again at build time. On a miss the
        # non-ollama branch below fell through to `provider_api_key`, i.e. the
        # newest *any* keyed model for the provider — so disabling or deleting a
        # model did not stop it. An agent kept running indefinitely on a sibling
        # model's key, which is exactly what the catalog exists to prevent.
        #
        # Raising here is what makes the claim true. A stale agent config now
        # fails its own build; `build_supervisor` isolates that per-agent so one
        # bad config cannot take down the whole supervisor.
        raise UnknownModelError(
            f"model {model!r} (provider {provider!r}) is not enabled in the catalog "
            f"for owner {owner_id!r} — enable it in Settings → Models & keys"
        )

    if provider == "ollama":
        from harness.app_config import load_app_config
        from harness.provider_probe import OLLAMA_CLOUD_DEFAULT_URL

        deployment = row.get("deployment") or "local"
        base_url = row.get("base_url")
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
        enc = row.get("api_key_encrypted")
        if enc:
            headers = {"Authorization": f"Bearer {decrypt(enc)}"}
            client_kwargs = dict(kwargs.get("client_kwargs") or {})
            client_kwargs.setdefault("headers", headers)
            kwargs["client_kwargs"] = client_kwargs
    else:
        enc = row.get("api_key_encrypted")
        key = SecretStr(decrypt(enc)) if enc else await provider_api_key(owner_id, provider)
        if key is not None:
            kwargs.setdefault(_KEY_KWARG.get(provider, _DEFAULT_KEY_KWARG), key.get_secret_value())
        # Reasoning models that reject function tools on Chat Completions.
        # Every model we build is tool-bound, so route them to /v1/responses.
        # `setdefault` keeps a per-agent model_params override authoritative.
        if provider == "openai" and _prefers_responses_api(model):
            kwargs.setdefault("use_responses_api", True)

    return init_chat_model(model=model, model_provider=lc_provider, **kwargs)


def structured_output(model: BaseChatModel, schema: type[BaseModel]) -> Runnable[Any, Any]:
    """``with_structured_output``, pinned to a non-streaming call.

    Always route structured output through this helper rather than calling
    ``model.with_structured_output`` directly.

    Why: LangGraph attaches a streaming callback handler to every node, so
    ``ainvoke`` silently takes the streaming path (``_should_stream`` returns
    True on an attached handler). On the OpenAI Responses API that path is
    broken for Pydantic schemas — langchain-openai hands the class straight to
    the SDK when not streaming (valid strict schema), but when streaming it
    converts ``model_json_schema()`` itself and force-sets ``strict=True``
    without adding ``additionalProperties: false`` or filling ``required``,
    which OpenAI rejects:

        Invalid schema for response_format 'PlanLLM': In context=(),
        'additionalProperties' is required to be supplied and to be false.

    Streaming a structured result buys nothing anyway — every caller awaits the
    fully-parsed object. Disabling it sidesteps the broken branch on all
    providers rather than special-casing OpenAI.
    """
    # Every real LangChain chat model is a Pydantic model, but `init_chat_model`
    # can hand back a proxy (and tests pass doubles). Degrade to a plain bind
    # rather than crashing — worst case is the streaming path above.
    copy = getattr(model, "model_copy", None)
    pinned: BaseChatModel = (
        cast(BaseChatModel, copy(update={"disable_streaming": True})) if callable(copy) else model
    )
    return pinned.with_structured_output(schema)


async def build_model_for(owner_id: str, model: str, params: dict[str, Any] | None = None) -> BaseChatModel:
    """Resolve a model name's provider from the catalog, then build it."""
    resolved = await resolve(owner_id, model)
    return await build_chat_model(owner_id, resolved.provider, model, params)
