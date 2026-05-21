"""Async psycopg connection pool, lazily initialised once per process."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

_pool: AsyncConnectionPool | None = None


async def init_pool(database_url: str) -> AsyncConnectionPool:
    global _pool
    if _pool is None:
        # `open=False` + explicit `open()` is the psycopg-pool 3.2 idiom that
        # avoids the deprecation warning emitted when you pass open=True at
        # construction.
        _pool = AsyncConnectionPool(conninfo=database_url, min_size=1, max_size=8, open=False)
        await _pool.open()
    return _pool


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def get_pool() -> AsyncConnectionPool:
    if _pool is None:
        raise RuntimeError("DB pool not initialised — call init_pool() first.")
    return _pool


@asynccontextmanager
async def connection() -> AsyncIterator[AsyncConnection]:
    pool = get_pool()
    async with pool.connection() as conn:
        yield conn
