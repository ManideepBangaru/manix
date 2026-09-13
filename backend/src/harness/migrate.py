"""Tiny migration runner. Applies any unapplied NNN_*.sql file in order.

Run as: ``uv run python -m harness.migrate``.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from sqlalchemy import text

from harness.bootstrap import bootstrap_postgres
from harness.db import ensure_database, get_engine
from harness.logging_setup import configure_logging, get_logger

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"
MIGRATION_FILENAME = re.compile(r"^(\d{3,})_.+\.sql$")

# Session-scoped advisory lock serialising the whole migrate run.
#
# The API process and the langgraph-api queue worker BOTH enter the control
# plane's lifespan, so both call this concurrently on every boot — and a second
# replica doubles that again. Unserialised, two runners read the same `applied`
# set, both try to apply 001, and the loser dies on a duplicate CREATE TRIGGER
# or on the migrations-table primary key, failing the boot.
#
# The memory server has its own runner against its own database with different
# bookkeeping (`schema_migrations`/`filename` vs ours). It uses a DIFFERENT
# constant, which makes the per-database-vs-cluster-wide question moot.
_MIGRATE_LOCK_ID = 0x6D616E78_01  # "manx" + 01

log = get_logger(__name__)


async def _ensure_table(conn) -> None:
    await conn.execute(
        text(
            "CREATE TABLE IF NOT EXISTS harness_schema_migrations ("
            "  version TEXT PRIMARY KEY,"
            "  applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()"
            ")"
        )
    )


async def _applied(conn) -> set[str]:
    rows = (await conn.execute(text("SELECT version FROM harness_schema_migrations"))).all()
    return {r[0] for r in rows}


def _discover() -> list[Path]:
    files = [p for p in MIGRATIONS_DIR.iterdir() if MIGRATION_FILENAME.match(p.name)]
    files.sort(key=lambda p: p.name)
    return files


async def run() -> None:
    configure_logging()
    await bootstrap_postgres()  # start docker / local pg if the configured server is down
    await ensure_database()     # CREATE DATABASE if missing
    engine = get_engine()

    # The lock is session-scoped, so it has to live on its own connection for
    # the whole run — the per-file work below deliberately uses a transaction
    # each (so a failing file rolls back its own INSERT with it) and a
    # transaction-scoped lock would be dropped at the first commit.
    #
    # The explicit unlock in `finally` is not optional: closing an async
    # connection returns it to the pool rather than to the server, and a
    # session-level lock would ride along on the pooled connection forever.
    async with engine.connect() as lock_conn:
        await lock_conn.execute(
            text("SELECT pg_advisory_lock(:k)"), {"k": _MIGRATE_LOCK_ID}
        )
        try:
            await _apply_all(engine)
        finally:
            await lock_conn.execute(
                text("SELECT pg_advisory_unlock(:k)"), {"k": _MIGRATE_LOCK_ID}
            )


async def _apply_all(engine) -> None:
    """Apply every unapplied migration. Caller holds the advisory lock."""
    async with engine.begin() as conn:
        await _ensure_table(conn)
        applied = await _applied(conn)

    for path in _discover():
        version = path.stem  # e.g. "001_init"
        if version in applied:
            log.info("migration.skip", version=version)
            continue
        sql = path.read_text(encoding="utf-8")
        log.info("migration.apply", version=version)
        async with engine.begin() as conn:
            # asyncpg's prepared-statement protocol rejects multi-statement scripts
            # ("cannot insert multiple commands into a prepared statement"). Drop
            # to the raw driver connection, whose .execute() runs simple-query
            # protocol — accepts entire SQL files including DO $$ blocks.
            raw = await conn.get_raw_connection()
            asyncpg_conn = raw.driver_connection  # type: ignore[attr-defined]
            await asyncpg_conn.execute(sql)
            await conn.execute(
                text("INSERT INTO harness_schema_migrations (version) VALUES (:v)"),
                {"v": version},
            )
        log.info("migration.done", version=version)


if __name__ == "__main__":
    asyncio.run(run())
