"""Environment-driven config for the memory server.

One module, one dataclass, no framework magic. Read from process env at
startup; explode loudly if required values are missing.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True, slots=True)
class Settings:
    database_url: str
    bearer_token: str
    owner_user_id: str
    host: str
    port: int
    # When true and the owner has zero semantic facts at startup, apply the
    # SEED list once so a cold `docker compose up` lands in a DoD-passing
    # state with no manual command. Won't touch an owner who already has any
    # facts (seed-sourced or hand-curated).
    autoseed_if_empty: bool
    # OpenAI API key — used at Tier-3 write time to embed doc summaries and
    # at similarity-search time to embed the query (plan §3.1, D3). NOT
    # required for Step 1 / Tier 2 reads, so we accept absence here and
    # raise inside `embeddings.embed_text` if a caller actually needs it.
    openai_api_key: str | None
    # text-embedding-3-small (1536) is the locked default. The VECTOR
    # column width is fixed at 1536; changing the model is only safe if
    # the new model also returns 1536 dims (the embeddings module asserts).
    embedding_model: str
    # Step 6 extractor model (ADR-0006). OpenAI chat-completions with
    # structured outputs. `gpt-4o-mini` is the cost-sensible default; the
    # extractor's job (single short turn, structured JSON output) doesn't
    # need a frontier model.
    extractor_model: str


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(
            f"Missing required env var {name}. See apps/memory-server/.env.example."
        )
    return value


_cached: Settings | None = None


def get_settings() -> Settings:
    """Return the process-wide Settings, loading once.

    Tools and embeddings code need access to the same Settings instance the
    server was booted with (OPENAI_API_KEY, embedding_model). Plumbing it
    through every call site would mean rewriting the tool registration
    surface; instead we cache here. `main()` calls `load_settings()` first,
    populating the cache; later callers hit the cache.
    """
    global _cached
    if _cached is None:
        _cached = load_settings()
    return _cached


def load_settings() -> Settings:
    # `load_dotenv` is a no-op when there's no .env on disk (e.g. inside the
    # Docker container, where compose injects env directly). Safe to call.
    load_dotenv()
    global _cached
    _cached = Settings(
        database_url=_require("MEMORY_DATABASE_URL"),
        bearer_token=_require("MEMORY_SERVER_BEARER_TOKEN"),
        # v1 = solo mode. ADR-0001 derives owner_user_id from the bearer
        # token; in v1 the mapping is "the configured token maps to this one
        # owner". In v2 (multi-tenant), this becomes a token→user lookup.
        owner_user_id=os.environ.get("MEMORY_SERVER_OWNER_ID", "me"),
        host=os.environ.get("MEMORY_SERVER_HOST", "0.0.0.0"),
        port=int(os.environ.get("MEMORY_SERVER_PORT", "8765")),
        autoseed_if_empty=os.environ.get("MEMORY_AUTOSEED_IF_EMPTY", "true").lower()
        in {"1", "true", "yes"},
        openai_api_key=os.environ.get("OPENAI_API_KEY") or None,
        embedding_model=os.environ.get(
            "MEMORY_EMBEDDING_MODEL", "text-embedding-3-small"
        ),
        extractor_model=os.environ.get(
            "MEMORY_EXTRACTOR_MODEL", "gpt-4o-mini"
        ),
    )
    return _cached
