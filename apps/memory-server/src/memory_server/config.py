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


def _require(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(
            f"Missing required env var {name}. See apps/memory-server/.env.example."
        )
    return value


def load_settings() -> Settings:
    # `load_dotenv` is a no-op when there's no .env on disk (e.g. inside the
    # Docker container, where compose injects env directly). Safe to call.
    load_dotenv()
    return Settings(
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
    )
