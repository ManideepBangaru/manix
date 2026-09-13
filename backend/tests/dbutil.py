"""Shared helpers for the Postgres-backed tests.

Four modules previously carried byte-identical copies of ``_postgres_reachable``
and three carried ``_sync``. They are here once so a fix lands in one place.

The ``get_engine.cache_clear()`` inside :func:`sync_run` is load-bearing, not
hygiene: the engine is ``@lru_cache``'d at module level and binds to whichever
event loop built it. Reusing it across ``asyncio.run`` calls raises
"attached to a different loop". Clear first, every time.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable, Coroutine, Iterator
from typing import Any

import pytest

_DEFAULT_URL = "postgresql://harness:harness@localhost:5432/harness"


def database_url() -> str:
    """Sync (psycopg-shaped) DSN for the test database."""
    url = os.environ.get("DATABASE_URL", _DEFAULT_URL)
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)


def postgres_reachable() -> bool:
    """True when a Postgres matching ``DATABASE_URL`` answers ``SELECT 1``.

    Deliberately a real connect rather than an env-var check: a set-but-wrong
    ``DATABASE_URL`` should skip, not fail the suite with a connection error.
    """
    import psycopg

    try:
        with psycopg.connect(database_url(), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


#: Module-level guard for DB-backed test modules:
#: ``pytestmark = requires_db``
requires_db = pytest.mark.skipif(
    not postgres_reachable(),
    reason="Postgres unreachable — start it with `docker compose up -d postgres`",
)


def sync_run(coro: Coroutine[Any, Any, Any]) -> Any:
    """Run one coroutine on a fresh loop with a freshly-built engine."""
    from harness.db import get_engine

    get_engine.cache_clear()
    return asyncio.run(coro)


def migrated_fixture(
    cleanup: Callable[[], Coroutine[Any, Any, None]] | None = None,
) -> Any:
    """Build a module-scoped autouse fixture that applies migrations.

    ``cleanup`` is an async zero-arg callable run at teardown, because each
    module owns different rows. Pass ``None`` when the module writes nothing.

    Usage::

        _migrated = migrated_fixture(_cleanup)
    """

    @pytest.fixture(scope="module", autouse=True)
    def _migrated() -> Iterator[None]:
        from harness.migrate import run as run_migrations

        sync_run(run_migrations())
        yield
        if cleanup is not None:
            sync_run(cleanup())

    return _migrated
