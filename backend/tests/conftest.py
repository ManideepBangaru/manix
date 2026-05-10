"""Pytest fixtures.

Tests that hit Postgres assume a local instance reachable via DATABASE_URL.
Start one with: ``docker compose up -d postgres``.
"""

from __future__ import annotations

import os
from pathlib import Path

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


@pytest.fixture(autouse=True)
def _isolate_skills_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test gets its own skills_root directory."""
    monkeypatch.setenv("HARNESS_SKILLS_ROOT", str(tmp_path / "skills"))
    # Bust the lru_cache so the new env var is picked up.
    from harness.config import get_settings

    get_settings.cache_clear()


@pytest.fixture
def has_db() -> bool:
    """True when DATABASE_URL points at a reachable Postgres."""
    return bool(os.environ.get("DATABASE_URL"))
