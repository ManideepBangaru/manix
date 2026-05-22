"""Async psycopg connection pool, lazily initialised once per process.

Step 2: every checked-out connection has the pgvector type adapter registered
via the pool's `configure` callback. Without this, reads come back as raw
strings and writes have to be string-cast. We pay the cost once per
connection (cached after `register_vector_async`) and `recall_similar_documents`
can bind a Python list directly.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from pgvector.psycopg import register_vector_async
from psycopg import AsyncConnection
from psycopg_pool import AsyncConnectionPool

_pool: AsyncConnectionPool | None = None


async def _configure_connection(conn: AsyncConnection) -> None:
    """Register the pgvector type adapter on each pooled connection.

    pgvector is created by migration 002 in the `memory` DB; this call is a
    no-op against any other DB. Registration is per-connection, so the pool
    runs it once for every connection it opens.
    """
    await register_vector_async(conn)


async def init_pool(database_url: str) -> AsyncConnectionPool:
    global _pool
    if _pool is None:
        # `open=False` + explicit `open()` is the psycopg-pool 3.2 idiom that
        # avoids the deprecation warning emitted when you pass open=True at
        # construction.
        _pool = AsyncConnectionPool(
            conninfo=database_url,
            min_size=1,
            max_size=8,
            open=False,
            configure=_configure_connection,
        )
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
