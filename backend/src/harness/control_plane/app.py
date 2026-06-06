"""Starlette ASGI app — mounted into LangGraph Server via langgraph.json#http.

LangGraph Server hosts:
  - /threads, /runs, /assistants, ...   (auto-generated SDK surface)
  - everything below                     (this app's routes)

Both share one process and one Postgres pool.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator


# ---------------------------------------------------------------------------
# Silence upstream noise at import time (before route discovery runs).
#
# langgraph_api parses every endpoint's docstring as YAML to extract OpenAPI
# metadata. Several of its own internal docstrings are plain prose with a
# trailing colon (e.g. "Events on this stream:") which yaml.safe_load chokes
# on. The error is caught and logged as a warning + traceback every boot.
# Drop those specific records — keep every other warning intact.
# ---------------------------------------------------------------------------
class _DropDocstringYamlNoise(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if "Unable to parse docstring from OpenAPI schema" in msg:
            return False
        if record.exc_info and record.name.startswith("langgraph_api"):
            exc_type = record.exc_info[0]
            if exc_type is not None and exc_type.__name__ == "ScannerError":
                return False
        return True


logging.getLogger("langgraph_api.utils").addFilter(_DropDocstringYamlNoise())

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from harness.checkpoint import get_checkpointer
from harness.config import get_settings
from harness.control_plane import agents, settings, skills, threads
from harness.control_plane._helpers import ok
from harness.logging_setup import configure_logging, get_logger
from harness.migrate import run as run_migrations

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: Starlette) -> AsyncIterator[None]:
    configure_logging()
    log.info("harness.boot")
    await run_migrations()  # bootstraps the DB if missing, then applies migrations
    await get_checkpointer()  # eager setup so the first request doesn't pay for it

    # First-boot convenience: seed one default agent so /chat works out of the
    # box. Wrapped so a seeding failure can NEVER take down the backend —
    # migrations + checkpointer above are critical path; this is not.
    settings = get_settings()
    if settings.autoseed_agent_if_empty:
        try:
            from harness.seed import autoseed_default_agent

            inserted = await autoseed_default_agent(settings.owner_id)
            if inserted:
                log.info("harness.autoseed_agent", inserted=inserted)
        except Exception:  # noqa: BLE001 — convenience step, never fatal
            log.warning("harness.autoseed_agent_failed", exc_info=True)

    log.info("harness.ready")
    yield
    log.info("harness.shutdown")


async def health(_request: Request) -> Response:
    return ok({"status": "ok"})


_routes: list[Route] = [
    Route("/health", health, methods=["GET"]),
    *agents.routes,
    *skills.routes,
    *threads.routes,
    *settings.routes,
]

app = Starlette(routes=_routes, lifespan=lifespan)
