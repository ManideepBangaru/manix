"""Tests for first-boot agent autoseed (harness/seed.py).

The provider-selection logic is pure and runs everywhere. The DB-touching
branches (insert-when-empty, skip-when-nonempty) need a real Postgres and skip
gracefully when one isn't reachable — same convention as test_routes.py.
"""

from __future__ import annotations

import os

import psycopg
import pytest
from sqlalchemy import text

# ---------------------------------------------------------------------------
# Pure: provider selection (no DB)
# ---------------------------------------------------------------------------


def test_pick_provider_prefers_anthropic(monkeypatch: pytest.MonkeyPatch) -> None:
    from harness import seed

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-x")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-x")
    assert seed._pick_configured_provider() == ("anthropic", "claude-haiku-4-5-20251001")


def test_pick_provider_falls_through_to_openai(monkeypatch: pytest.MonkeyPatch) -> None:
    from harness import seed

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai-x")
    assert seed._pick_configured_provider() == ("openai", "gpt-4o-mini")


def test_pick_provider_excludes_ollama_returns_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No cloud key → None. Ollama is intentionally NOT a fallback."""
    from harness import seed

    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    assert seed._pick_configured_provider() is None


# ---------------------------------------------------------------------------
# DB-backed: autoseed_default_agent (skip if Postgres unreachable)
# ---------------------------------------------------------------------------


def _postgres_reachable() -> bool:
    url = os.environ.get(
        "DATABASE_URL", "postgresql://harness:harness@localhost:5432/harness"
    )
    sync_url = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    try:
        with psycopg.connect(sync_url, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


_db = pytest.mark.skipif(
    not _postgres_reachable(),
    reason="Postgres unreachable — start it with `docker compose up -d postgres`",
)

_TEST_OWNER = "seedtest-owner"


@pytest.fixture(autouse=True)
def _fresh_engine():
    """harness.db caches the async engine (and its pool) via lru_cache. Under
    pytest-asyncio's per-test event loops, a cached engine bound to a prior
    (now-closed) loop raises 'Event loop is closed'. Clear the cache around
    each test so the engine is rebuilt on the current test's loop."""
    from harness.db import get_engine

    get_engine.cache_clear()
    yield
    get_engine.cache_clear()


@pytest.fixture
def _clean_owner():
    """Remove the test owner's agents before and after, so we control the
    empty/non-empty branch deterministically.

    Uses a SYNC psycopg connection (like test_routes.py) rather than the async
    pool — the pool is bound to a particular event loop and a teardown that
    runs after pytest-asyncio closes the per-test loop would raise
    'Event loop is closed'."""
    url = os.environ.get(
        "DATABASE_URL", "postgresql://harness:harness@localhost:5432/harness"
    )
    sync_url = url.replace("postgresql+asyncpg://", "postgresql://", 1)

    def _wipe() -> None:
        with psycopg.connect(sync_url) as conn:
            conn.execute(
                "DELETE FROM agent_configs WHERE owner_id = %s", (_TEST_OWNER,)
            )
            conn.commit()

    _wipe()
    yield
    _wipe()


@_db
async def test_autoseed_inserts_when_empty(
    monkeypatch: pytest.MonkeyPatch, _clean_owner: None
) -> None:
    from harness import seed
    from harness.db import connection

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-x")

    inserted = await seed.autoseed_default_agent(_TEST_OWNER)
    assert inserted == 1

    async with connection() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT name, provider, subagent_enabled FROM agent_configs "
                    "WHERE owner_id = :u"
                ),
                {"u": _TEST_OWNER},
            )
        ).mappings().first()
    assert row is not None
    assert row["name"] == "assistant"
    assert row["provider"] == "anthropic"
    assert row["subagent_enabled"] is True


@_db
async def test_autoseed_skips_when_agents_exist(
    monkeypatch: pytest.MonkeyPatch, _clean_owner: None
) -> None:
    from harness import seed

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-x")

    first = await seed.autoseed_default_agent(_TEST_OWNER)
    assert first == 1
    # Second call is idempotent — owner already has an agent.
    second = await seed.autoseed_default_agent(_TEST_OWNER)
    assert second == 0


@_db
async def test_autoseed_skips_without_cloud_provider(
    monkeypatch: pytest.MonkeyPatch, _clean_owner: None
) -> None:
    from harness import seed

    for var in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    inserted = await seed.autoseed_default_agent(_TEST_OWNER)
    assert inserted == 0
