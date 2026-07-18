"""model_registry — provider resolution, key decryption, catalog (ADR-0009).

DB-backed, like the route tests: skips when Postgres is unreachable.

These tests are sync functions that drive their async work via ``asyncio.run``.
Each call clears the ``@lru_cache``'d engine first so a fresh AsyncEngine is
built on that call's event loop — the module-level engine cannot be reused
across loops (it would raise "attached to a different loop").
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

OWNER = "me"
_PREFIX = "reg-test-"


def _sync(coro: Coroutine[Any, Any, Any]) -> Any:
    from harness.db import get_engine

    get_engine.cache_clear()  # rebuild the engine on this asyncio.run's loop
    return asyncio.run(coro)


@pytest.fixture(scope="module", autouse=True)
def _migrated():
    from harness.migrate import run as run_migrations

    _sync(run_migrations())
    yield
    from harness.db import transaction

    async def _cleanup() -> None:
        async with transaction() as conn:
            await conn.execute(
                text("DELETE FROM models WHERE owner_id = :o AND model LIKE :p"),
                {"o": OWNER, "p": f"{_PREFIX}%"},
            )

    _sync(_cleanup())


async def _insert(provider: str, model: str, *, key: str | None, enabled: bool = True) -> None:
    from harness import model_registry
    from harness.crypto import encrypt
    from harness.db import transaction

    enc = encrypt(key) if key else None
    async with transaction() as conn:
        await conn.execute(
            text(
                "INSERT INTO models (owner_id, provider, model, api_key_encrypted, enabled) "
                "VALUES (:o, :p, :m, :k, :e) "
                "ON CONFLICT (owner_id, provider, model) DO UPDATE SET "
                "api_key_encrypted = EXCLUDED.api_key_encrypted, enabled = EXCLUDED.enabled"
            ),
            {"o": OWNER, "p": provider, "m": model, "k": enc, "e": enabled},
        )
    model_registry.invalidate(OWNER)


def test_resolve_returns_provider_and_decrypted_key() -> None:
    async def _body() -> None:
        from harness import model_registry

        await _insert("anthropic", f"{_PREFIX}claude", key="sk-abc")
        resolved = await model_registry.resolve(OWNER, f"{_PREFIX}claude")
        assert resolved.provider == "anthropic"
        assert resolved.api_key is not None
        assert resolved.api_key.get_secret_value() == "sk-abc"

    _sync(_body())


def test_unknown_model_raises() -> None:
    async def _body() -> None:
        from harness import model_registry

        with pytest.raises(model_registry.UnknownModelError):
            await model_registry.resolve(OWNER, f"{_PREFIX}does-not-exist")

    _sync(_body())


def test_disabled_model_excluded_from_resolve() -> None:
    async def _body() -> None:
        from harness import model_registry

        await _insert("openai", f"{_PREFIX}gpt-off", key="sk-x", enabled=False)
        with pytest.raises(model_registry.UnknownModelError):
            await model_registry.resolve(OWNER, f"{_PREFIX}gpt-off")

    _sync(_body())


def test_provider_api_key() -> None:
    async def _body() -> None:
        from harness import model_registry

        await _insert("openai", f"{_PREFIX}gpt-keyed", key="sk-openai-key")
        key = await model_registry.provider_api_key(OWNER, "openai")
        assert key is not None
        assert key.get_secret_value() == "sk-openai-key"

    _sync(_body())


def test_list_models_reports_has_key_not_key() -> None:
    async def _body() -> None:
        from harness import model_registry

        await _insert("google", f"{_PREFIX}gemini", key="goog-key")
        entries = await model_registry.list_models(OWNER)
        entry = next(e for e in entries if e.model == f"{_PREFIX}gemini")
        assert entry.provider == "google"
        assert entry.has_key is True
        assert "goog-key" not in entry.model_dump_json()

    _sync(_body())


def test_build_chat_model_ollama_needs_no_key() -> None:
    async def _body() -> None:
        from harness import model_registry

        # ollama construction hits no network and needs no API key.
        model = await model_registry.build_chat_model(OWNER, "ollama", "llama3.2")
        assert model is not None

    _sync(_body())


def test_is_enabled() -> None:
    async def _body() -> None:
        from harness import model_registry

        await _insert("anthropic", f"{_PREFIX}on", key="sk-a", enabled=True)
        await _insert("anthropic", f"{_PREFIX}off", key="sk-a", enabled=False)
        assert await model_registry.is_enabled(OWNER, "anthropic", f"{_PREFIX}on") is True
        assert await model_registry.is_enabled(OWNER, "anthropic", f"{_PREFIX}off") is False
        assert await model_registry.is_enabled(OWNER, "openai", f"{_PREFIX}on") is False

    _sync(_body())


def test_build_chat_model_ollama_cloud_uses_row_base_url() -> None:
    async def _body() -> None:
        from harness import model_registry
        from harness.db import transaction

        # Seed a cloud ollama row with a custom base_url.
        async with transaction() as conn:
            await conn.execute(
                text(
                    "INSERT INTO models (owner_id, provider, model, enabled, deployment, base_url) "
                    "VALUES (:o, 'ollama', :m, TRUE, 'cloud', :url) "
                    "ON CONFLICT (owner_id, provider, model) DO UPDATE SET "
                    "deployment='cloud', base_url=EXCLUDED.base_url, enabled=TRUE"
                ),
                {"o": OWNER, "m": f"{_PREFIX}cloud", "url": "https://my-ollama.example.com"},
            )
        model_registry.invalidate(OWNER)
        built = await model_registry.build_chat_model(OWNER, "ollama", f"{_PREFIX}cloud")
        # ChatOllama exposes the resolved base_url attribute.
        assert getattr(built, "base_url", "") == "https://my-ollama.example.com"

    _sync(_body())


def test_build_chat_model_ollama_sets_default_num_ctx() -> None:
    async def _body() -> None:
        from harness import model_registry

        # Ollama defaults num_ctx to a small value (~4096), which starves the
        # deepagent prompt; we raise it off the floor by default.
        built = await model_registry.build_chat_model(OWNER, "ollama", "llama3.2")
        assert getattr(built, "num_ctx", None) == model_registry._OLLAMA_DEFAULT_NUM_CTX

    _sync(_body())


def test_build_chat_model_ollama_num_ctx_override_wins() -> None:
    async def _body() -> None:
        from harness import model_registry

        # A per-agent model_params num_ctx overrides the default (setdefault).
        built = await model_registry.build_chat_model(
            OWNER, "ollama", "llama3.2", {"num_ctx": 2048}
        )
        assert getattr(built, "num_ctx", None) == 2048

    _sync(_body())
