"""Tiny migration runner.

Applies `migrations/NNN_*.sql` against the memory DB in lexical order.
Idempotent: tracks applied filenames in a `schema_migrations` table.

This is not Alembic. We don't need it yet. When the memory server gains
production migrations (rename columns, multi-step rewrites), upgrade then.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse, urlunparse

import structlog
from psycopg import AsyncConnection, errors as pg_errors

from .config import load_settings

log = structlog.get_logger()

# Session-scoped advisory lock serialising bootstrap (create-db + migrate +
# seed). The server's lifespan runs this on every boot, and `memory-server-migrate`
# is a published entrypoint, so two runners can race: both read the same
# `applied` set and the loser dies on the schema_migrations primary key.
#
# Deliberately a DIFFERENT constant from the harness runner's
# (`harness.migrate._MIGRATE_LOCK_ID`). The two target different databases with
# different bookkeeping tables, and distinct ids sidestep the question of
# whether advisory locks are per-database or cluster-wide.
_BOOTSTRAP_LOCK_ID = 0x6D616E78_02  # "manx" + 02


async def ensure_database(database_url: str) -> None:
    """Make sure the target database in `database_url` exists.

    PG does not allow CREATE DATABASE inside a transaction, so we connect to
    the `postgres` maintenance DB on the same server and create the target
    DB if absent. Idempotent: a no-op when the DB already exists.

    This lets `docker compose up memory-server` work against either a fresh
    pgdata volume (init script handles it) or a pre-existing one (this
    function handles it).
    """
    parsed = urlparse(database_url)
    target_db = parsed.path.lstrip("/")
    if not target_db:
        raise RuntimeError(f"Database name missing from MEMORY_DATABASE_URL ({database_url}).")

    maintenance_url = urlunparse(parsed._replace(path="/postgres"))
    async with await AsyncConnection.connect(maintenance_url, autocommit=True) as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (target_db,))
            if await cur.fetchone() is None:
                log.info("creating database", db=target_db)
                # Identifier interpolation — `target_db` came from our own
                # config, not user input. Quoted to handle case-sensitive
                # names safely.
                #
                # CREATE DATABASE cannot run inside a transaction, so it cannot
                # be covered by the bootstrap advisory lock (which lives on a
                # connection to the database we are about to create). This
                # check-then-act therefore stays racy by construction — two
                # boots can both see "absent" and both try to create. Catching
                # DuplicateDatabase is the fix: the loser simply proceeds.
                try:
                    await cur.execute(f'CREATE DATABASE "{target_db}"')
                    log.info("created database", db=target_db)
                except pg_errors.DuplicateDatabase:
                    log.info("database created concurrently, continuing", db=target_db)
            else:
                log.debug("database already exists", db=target_db)


def _migrations_dir() -> Path:
    """Locate the migrations directory.

    1. `$MEMORY_SERVER_MIGRATIONS_DIR` env override (Docker / CI).
    2. `<project_root>/migrations` when running from the repo (uv run).
    3. `/app/migrations` when running inside the bundled Docker image.
    """
    override = os.environ.get("MEMORY_SERVER_MIGRATIONS_DIR")
    if override:
        return Path(override)

    candidates = [
        # Repo layout: src/memory_server/migrate.py → ../../../migrations
        Path(__file__).resolve().parents[2] / "migrations",
        # Docker layout (WORKDIR /app, COPY migrations ./migrations)
        Path("/app/migrations"),
    ]
    for c in candidates:
        if c.is_dir():
            return c
    return candidates[0]


MIGRATIONS_DIR = _migrations_dir()


async def apply_migrations(database_url: str) -> None:
    async with await AsyncConnection.connect(database_url, autocommit=False) as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    filename   TEXT PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            await conn.commit()

            await cur.execute("SELECT filename FROM schema_migrations")
            applied = {row[0] for row in await cur.fetchall()}

        files = sorted(p for p in MIGRATIONS_DIR.glob("*.sql"))
        if not files:
            log.warning("no migration files found", dir=str(MIGRATIONS_DIR))
            return

        for path in files:
            name = path.name
            if name in applied:
                log.debug("migration already applied", file=name)
                continue
            sql = path.read_text()
            log.info("applying migration", file=name)
            async with conn.cursor() as cur:
                await cur.execute(sql)
                await cur.execute(
                    "INSERT INTO schema_migrations (filename) VALUES (%s)",
                    (name,),
                )
            await conn.commit()
            log.info("applied migration", file=name)


@asynccontextmanager
async def bootstrap_lock(database_url: str) -> AsyncIterator[None]:
    """Hold the session-scoped bootstrap lock for the duration of the block.

    Shared by :func:`bootstrap` and by the autoseed, so migrating and seeding
    cannot interleave between two concurrently-booting processes.
    """
    async with await AsyncConnection.connect(database_url, autocommit=True) as conn:
        async with conn.cursor() as cur:
            await cur.execute("SELECT pg_advisory_lock(%s)", (_BOOTSTRAP_LOCK_ID,))
        try:
            yield
        finally:
            async with conn.cursor() as cur:
                await cur.execute("SELECT pg_advisory_unlock(%s)", (_BOOTSTRAP_LOCK_ID,))


async def bootstrap(database_url: str) -> None:
    """One-shot: create DB if missing, then apply pending migrations.

    ``ensure_database`` runs outside the lock because the lock lives on a
    connection to the database it may still be creating; it guards itself by
    catching ``DuplicateDatabase`` instead.
    """
    await ensure_database(database_url)
    async with bootstrap_lock(database_url):
        await apply_migrations(database_url)


def main() -> None:
    structlog.configure(processors=[structlog.dev.ConsoleRenderer()])
    settings = load_settings()
    try:
        asyncio.run(bootstrap(settings.database_url))
    except Exception as exc:
        log.error("migration failed", error=str(exc))
        sys.exit(1)


if __name__ == "__main__":
    main()
