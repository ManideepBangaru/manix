"""Starlette ASGI app — mounted into LangGraph Server via langgraph.json#http.

LangGraph Server hosts:
  - /threads, /runs, /assistants, ...   (auto-generated SDK surface)
  - everything below                     (this app's routes)

Both share one process and one Postgres pool.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager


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

from harness.app_config import load_app_config
from harness.checkpoint import get_checkpointer
from harness.control_plane import agents, generate, models, settings, skills, threads
from harness.control_plane._helpers import ok
from harness.logging_setup import configure_logging, get_logger
from harness.migrate import run as run_migrations
from harness.seed import seed_default_agent, seed_example_skill
from harness.skill_import import import_legacy_skill_folders

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(_app: Starlette) -> AsyncIterator[None]:
    configure_logging()
    log.info("harness.boot")
    await run_migrations()  # bootstraps the DB if missing, then applies migrations
    await load_app_config()  # prime the app-config cache (owner id, urls, flags)
    await import_legacy_skill_folders()  # one-time: pre-005 skill folders → DB
    await seed_default_agent()  # first boot: one agent on the chosen provider
    await seed_example_skill()  # first boot: an example skill so /skills isn't empty
    await get_checkpointer()  # eager setup so the first request doesn't pay for it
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
    *models.routes,
    *generate.routes,
]

app = Starlette(routes=_routes, lifespan=lifespan)
