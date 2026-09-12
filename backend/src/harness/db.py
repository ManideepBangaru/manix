"""Database engine + session helpers (SQLAlchemy 2.0 async + asyncpg).

Schema is managed by raw SQL migrations under ``backend/migrations/``. We use
SQLAlchemy core only — no ORM models — because the tables are simple and the
query shapes are explicit. This also keeps the ORM out of the LangGraph graph
hot path.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from harness.config import get_settings


def _to_async_url(url: str) -> str:
    # Migration runner + PostgresSaver want the sync URL form
    # (postgresql://). SQLAlchemy async needs postgresql+asyncpg://.
    if url.startswith("postgresql+asyncpg://"):
        return url
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://") :]
    return url


@lru_cache(maxsize=1)
def get_engine() -> AsyncEngine:
    return create_async_engine(
        _to_async_url(get_settings().database_url),
        pool_pre_ping=True,
        pool_size=10,
        max_overflow=10,
    )


@asynccontextmanager
async def connection() -> AsyncIterator[AsyncConnection]:
    async with get_engine().connect() as conn:
        yield conn


@asynccontextmanager
async def transaction() -> AsyncIterator[AsyncConnection]:
    async with get_engine().begin() as conn:
        yield conn


def sync_database_url() -> str:
    """Sync URL form, used by PostgresSaver and the migration runner."""
    url = get_settings().database_url
    if url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + url[len("postgresql+asyncpg://") :]
    return url


async def ensure_database() -> None:
    """Create the target database if it does not exist.

    First-run convenience: connect to the ``postgres`` maintenance DB on the
    same server, ``CREATE DATABASE`` if missing. No-op when the target DB is
    already there. Raises if the server itself is unreachable, since at that
    point the operator needs to fix the env / start Postgres.
    """
    from urllib.parse import urlparse, urlunparse

    import asyncpg

    url = sync_database_url()
    parsed = urlparse(url)
    target = parsed.path.lstrip("/")
    if not target:
        return  # nothing to do — URL has no DB path component

    # Fast path: target DB is reachable.
    try:
        conn = await asyncpg.connect(url)
        await conn.close()
        return
    except asyncpg.InvalidCatalogNameError:
        pass  # DB doesn't exist — proceed to create
    except (OSError, asyncpg.CannotConnectNowError) as e:
        raise RuntimeError(f"Postgres unreachable at {parsed.hostname}:{parsed.port}: {e}") from e

    admin_url = urlunparse(parsed._replace(path="/postgres"))
    admin = await asyncpg.connect(admin_url)
    try:
        exists = await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", target)
        if not exists:
            # Identifier interpolation is unavoidable for CREATE DATABASE; the
            # name comes from our own env, not user input. Still, quote it.
            safe = target.replace('"', '""')
            await admin.execute(f'CREATE DATABASE "{safe}"')
    finally:
        await admin.close()
