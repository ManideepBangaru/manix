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
from typing import Any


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
from harness.control_plane import agents, generate, models, settings, skills, threads
from harness.control_plane._helpers import ok
from harness.logging_setup import configure_logging, get_logger
from harness.migrate import run as run_migrations
from harness.seed import seed_default_agent, seed_example_skill
from harness.skill_import import import_legacy_skill_folders

log = get_logger(__name__)


# Boot steps that fail soft, recorded so /health can admit it.
#
# Seeding and the legacy skill import swallow every exception into a log
# warning, which is the right call — a broken seed should not stop the server
# from booting so the user can go fix it in the UI. But it meant a failed
# install reported "ok" with an empty agent roster and no signal anywhere except
# a container log line nobody reads. These are the same warnings, kept where an
# HTTP client can see them.
_boot_errors: dict[str, str] = {}


async def _boot_step(name: str, coro: Any) -> None:
    """Run one fail-soft boot step, recording any failure for /health."""
    try:
        await coro
        _boot_errors.pop(name, None)
    except Exception as exc:  # noqa: BLE001 — boot must continue
        _boot_errors[name] = f"{type(exc).__name__}: {exc}"
        log.warning("harness.boot_step_failed", step=name, error=str(exc))


@asynccontextmanager
async def lifespan(_app: Starlette) -> AsyncIterator[None]:
    configure_logging()
    log.info("harness.boot")
    # Migrations and app-config deliberately do NOT go through _boot_step:
    # without a schema or an owner id nothing else can work, so those still
    # fail the boot loudly rather than degrading.
    await run_migrations()
    await load_app_config()
    await _boot_step("skill_import", import_legacy_skill_folders())
    await _boot_step("seed_default_agent", seed_default_agent())
    await _boot_step("seed_example_skill", seed_example_skill())
    log.info("harness.ready", boot_errors=sorted(_boot_errors))
    yield
    log.info("harness.shutdown")


async def health(_request: Request) -> Response:
    """200 either way — the server is serving. ``boot_errors`` is the detail.

    Not a 503: a degraded install is still usable (you can add a model, create
    an agent), and flipping the container unhealthy would restart-loop it
    instead of letting the user fix the cause.
    """
    if _boot_errors:
        return ok({"status": "degraded", "boot_errors": _boot_errors})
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
