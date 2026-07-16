"""Pytest fixtures.

Tests that hit Postgres assume a local instance reachable via DATABASE_URL.
Start one with: ``docker compose up -d postgres``.
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

# ``langgraph_runtime`` is imported transitively by control-plane modules
# (e.g. ``threads.py``) and refuses to import without this env var set. In
# normal operation it is set by ``langgraph dev`` / ``langgraph build``;
# tests must set it before any harness import happens.
os.environ.setdefault("LANGGRAPH_RUNTIME_EDITION", "inmem")

# ``langgraph_runtime`` reads its DB config under the key ``DATABASE_URI``
# (not ``DATABASE_URL``) via Starlette's ``Config``. ``langgraph dev`` sets
# this; tests need it for routes that touch ``langgraph_runtime`` (threads).
os.environ.setdefault(
    "DATABASE_URI",
    os.environ.get("DATABASE_URL", "postgresql://harness:harness@localhost:5432/harness"),
)
# Inmem edition doesn't connect to Redis but its config layer demands the
# env var be present. Dummy value is fine — never dialed.
os.environ.setdefault("REDIS_URI", "redis://localhost:6379")

# Secrets are encrypted at rest (ADR-0009). Tests need a valid Fernet key in
# the env before any harness import; there is no .env anymore. A fresh key per
# session is fine — the test DB is disposable.
if not os.environ.get("HARNESS_ENCRYPTION_KEY"):
    from cryptography.fernet import Fernet

    os.environ["HARNESS_ENCRYPTION_KEY"] = Fernet.generate_key().decode()


@pytest.fixture(autouse=True)
def _reset_caches() -> Iterator[None]:
    """Bust in-process config/model caches so tests don't see stale rows."""
    from harness import model_registry
    from harness.app_config import invalidate_app_config

    model_registry.invalidate()
    invalidate_app_config()
    yield
    model_registry.invalidate()
    invalidate_app_config()


@pytest.fixture
def has_db() -> bool:
    """True when DATABASE_URL points at a reachable Postgres."""
    return bool(os.environ.get("DATABASE_URL"))
