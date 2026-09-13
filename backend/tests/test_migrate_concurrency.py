"""The migration runner must survive concurrent boots.

Not a hypothetical: the API process and the langgraph-api queue worker both
enter the control plane's lifespan, so `migrate.run()` is called twice on every
single `docker compose up` — and a second replica doubles it again. Before the
advisory lock, two runners could read the same `applied` set, both try to apply
the same file, and the loser would die on a duplicate CREATE TRIGGER or on the
migrations-table primary key, failing the boot.

DB-backed, so it skips without Postgres. That is a real gap — there is no CI, so
this only runs for someone with `docker compose up -d postgres` going.
"""

from __future__ import annotations

import asyncio

from sqlalchemy import text

from tests.dbutil import requires_db, sync_run

pytestmark = requires_db


def test_concurrent_migrate_runs_all_succeed() -> None:
    """Five simultaneous runners: all return, none raises."""
    from harness.migrate import run as run_migrations

    async def _five() -> list[object]:
        return await asyncio.gather(
            *(run_migrations() for _ in range(5)), return_exceptions=True
        )

    results = sync_run(_five())

    failures = [r for r in results if isinstance(r, BaseException)]
    assert not failures, f"concurrent migrate raised: {failures!r}"


def test_migrate_releases_its_advisory_lock() -> None:
    """A leaked session lock would wedge every later boot.

    The runner holds the lock on a dedicated connection and unlocks in a
    `finally`, because closing an async connection returns it to the pool
    rather than to the server — a session-level lock would otherwise ride along
    on the pooled connection indefinitely.
    """
    from harness.db import get_engine
    from harness.migrate import _MIGRATE_LOCK_ID
    from harness.migrate import run as run_migrations

    async def _check() -> int:
        await run_migrations()
        engine = get_engine()
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "SELECT count(*) FROM pg_locks "
                        "WHERE locktype = 'advisory' AND objid = :k"
                    ),
                    {"k": _MIGRATE_LOCK_ID & 0xFFFFFFFF},
                )
            ).first()
        return int(row[0]) if row else -1

    assert sync_run(_check()) == 0
