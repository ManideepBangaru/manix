"""setup_cli.apply — idempotent config writes into Postgres (ADR-0010).

DB-backed; skips when Postgres is unreachable. Sync tests drive async work via
``asyncio.run`` with a fresh engine per loop (see test_model_registry).
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Coroutine
from typing import Any

import psycopg
import pytest
from sqlalchemy import text


def _postgres_reachable() -> bool:
    url = os.environ.get("DATABASE_URL", "postgresql://harness:harness@localhost:5432/harness")
    sync_url = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    try:
        with psycopg.connect(sync_url, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _postgres_reachable(),
    reason="Postgres unreachable — start it with `docker compose up -d postgres`",
)

_MODEL = "setup-test-claude"


def _sync(coro: Coroutine[Any, Any, Any]) -> Any:
    from harness.db import get_engine

    get_engine.cache_clear()
    return asyncio.run(coro)


@pytest.fixture(scope="module", autouse=True)
def _migrated():
    from harness.migrate import run as run_migrations

    _sync(run_migrations())
    yield
    from harness.db import transaction

    async def _cleanup() -> None:
        async with transaction() as conn:
            await conn.execute(text("DELETE FROM models WHERE model = :m"), {"m": _MODEL})

    _sync(_cleanup())


def _payload():
    from harness.setup_cli import SetupPayload

    return SetupPayload.model_validate(
        {
            "owner_id": "me",
            "api_keys": {"anthropic": "sk-first"},
            "models": [{"provider": "anthropic", "model": _MODEL, "enabled": True}],
            "supervisor_model": _MODEL,
            "memory_bearer_token": "tok-123",
        }
    )


def test_apply_is_idempotent_and_sets_default() -> None:
    async def _body() -> None:
        from harness import model_registry
        from harness.setup_cli import apply, status

        await apply(_payload())
        await apply(_payload())  # second run must not duplicate

        model_registry.invalidate("me")
        provider, model = await model_registry.default_provider_and_model("me")
        assert model == _MODEL and provider == "anthropic"

        st = await status("me")
        assert "anthropic" in st["configured_providers"]
        assert st["supervisor_model"] == _MODEL

    _sync(_body())


def test_apply_rotates_key() -> None:
    async def _body() -> None:
        from harness import model_registry
        from harness.setup_cli import SetupPayload, apply

        rotated = SetupPayload.model_validate(
            {
                "owner_id": "me",
                "api_keys": {"anthropic": "sk-rotated"},
                "models": [{"provider": "anthropic", "model": _MODEL}],
                "supervisor_model": _MODEL,
            }
        )
        await apply(rotated)
        model_registry.invalidate("me")
        resolved = await model_registry.resolve("me", _MODEL)
        assert resolved.api_key is not None
        assert resolved.api_key.get_secret_value() == "sk-rotated"

    _sync(_body())
