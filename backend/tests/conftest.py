"""Pytest fixtures.

Tests that hit Postgres assume a local instance reachable via DATABASE_URL.
Start one with: ``docker compose up -d postgres``.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest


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
