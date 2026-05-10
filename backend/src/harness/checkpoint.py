"""Single shared PostgresSaver for supervisor + every subagent.

This is *the* non-negotiable invariant from ARCHITECTURE.md: supervisor and
all subagents share one checkpointer instance so HITL ``interrupt()`` calls
unwind cleanly across the subagent-as-tool boundary.

Backed by an ``AsyncConnectionPool`` rather than a single AsyncConnection so
idle/dropped connections are reaped and replaced — a single long-lived
``AsyncConnection`` cached at module level breaks across hot reloads and
network blips with ``OperationalError: the connection is closed``.
"""

from __future__ import annotations

import asyncio

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg_pool import AsyncConnectionPool

from harness.db import sync_database_url

_pool: AsyncConnectionPool | None = None
_saver: AsyncPostgresSaver | None = None
_setup_done: bool = False
_lock = asyncio.Lock()


def _connection_kwargs() -> dict:
    return {"autocommit": True, "prepare_threshold": 0}


async def get_checkpointer() -> AsyncPostgresSaver:
    """Return the process-wide AsyncPostgresSaver, setting up tables once."""
    global _pool, _saver, _setup_done

    async with _lock:
        if _pool is None:
            _pool = AsyncConnectionPool(
                conninfo=sync_database_url(),
                max_size=20,
                kwargs=_connection_kwargs(),
                open=False,
            )
            await _pool.open()

        if _saver is None:
            _saver = AsyncPostgresSaver(conn=_pool)  # type: ignore[arg-type]

        if not _setup_done:
            await _saver.setup()
            _setup_done = True

    return _saver
