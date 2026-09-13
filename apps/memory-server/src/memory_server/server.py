"""FastMCP entrypoint + ASGI wiring.

We do not call `mcp.run(...)` because Step 1 needs three things stock FastMCP
doesn't ship together:

  1. Bearer-token auth derived from env (ADR-0001).
  2. An unauthenticated `/healthz` for Docker / Inspector probing.
  3. The FastMCP streamable-HTTP app mounted under the same Starlette host.

So we grab FastMCP's ASGI app via `mcp.http_app()` and mount it inside a
Starlette app with our middleware on top. uvicorn launches the result.
"""

from __future__ import annotations

import logging
import sys
from contextlib import asynccontextmanager
from typing import AsyncIterator

import structlog
import uvicorn
from fastmcp import FastMCP
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from .auth import BearerAuthMiddleware
from .config import Settings, load_settings
from .db import close_pool, connection, init_pool
from .migrate import bootstrap as bootstrap_db
from .migrate import bootstrap_lock
from .seed import seed_if_empty
from . import resources, tools


def _configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.add_log_level,
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
    )


def build_mcp() -> FastMCP:
    """Construct the FastMCP server with tools + resources registered.

    Factored out so tests can build a fresh instance per case.
    """
    mcp = FastMCP(
        name="manix-memory",
        instructions=(
            "Long-term memory for the user. Tools and resources here are "
            "scoped to the authenticated owner_user_id; clients cannot "
            "address another user's memory."
        ),
    )
    tools.register(mcp)
    resources.register(mcp)
    return mcp


def build_app(settings: Settings) -> Starlette:
    """Build the composed ASGI app: bearer auth → FastMCP under /mcp + /healthz."""
    mcp = build_mcp()
    mcp_app = mcp.http_app(path="/mcp")

    log = structlog.get_logger()

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        log.info("memory-server.startup", port=settings.port, owner=settings.owner_user_id)
        # Self-bootstrap on every boot: create the target DB if missing and
        # apply any pending migrations. Both steps are idempotent and fast.
        # This is what makes `docker compose up memory-server` work against a
        # cold pgdata volume or an existing one with no manual prep.
        await bootstrap_db(settings.database_url)
        await init_pool(settings.database_url)
        if settings.autoseed_if_empty:
            # Same advisory lock as the migration runner: seed_if_empty is a
            # check-then-act ("no facts yet?" then insert), so two processes
            # booting together would both see empty and both seed. The lock
            # uses its own connection rather than one from the pool, so it
            # cannot contend with the inserts it guards.
            async with bootstrap_lock(settings.database_url):
                inserted = await seed_if_empty(settings.owner_user_id)
            if inserted:
                log.info("memory-server.autoseed", inserted=inserted)
        # FastMCP's HTTP app has its own lifespan (session manager). Mounted
        # apps don't propagate lifespans to the parent, so we drive its
        # `router.lifespan_context` inside ours — its session manager
        # starts/stops in lockstep with our pool.
        async with mcp_app.router.lifespan_context(app):
            try:
                yield
            finally:
                await close_pool()
                log.info("memory-server.shutdown")

    async def healthz(_: Request) -> JSONResponse:
        """Liveness AND readiness — the DB is the only dependency that matters.

        This was a static 200, so compose reported the service healthy exactly
        when it was most broken: pool dead, every tool call failing, container
        green. Nothing gates its own startup on this healthcheck, so a 503 here
        marks only the memory server unhealthy — which is the truth.
        """
        try:
            async with connection() as conn:
                await conn.execute("SELECT 1")
        except Exception as exc:  # noqa: BLE001
            log.warning("memory-server.healthz_db_failed", error=str(exc))
            return JSONResponse(
                {"status": "error", "service": "memory-server", "db": str(exc)[:200]},
                status_code=503,
            )
        return JSONResponse({"status": "ok", "service": "memory-server"})

    return Starlette(
        debug=False,
        lifespan=lifespan,
        middleware=[Middleware(BearerAuthMiddleware, settings=settings)],
        routes=[
            Route("/healthz", healthz, methods=["GET"]),
            Mount("/", app=mcp_app),
        ],
    )


def main() -> None:
    _configure_logging()
    settings = load_settings()
    app = build_app(settings)
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
