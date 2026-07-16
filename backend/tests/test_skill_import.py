"""skill_import — one-time backfill of legacy on-disk skill folders (ADR-0011).

DB-backed; skips when Postgres is unreachable. Sync tests drive async work via
``asyncio.run`` with a fresh engine per loop (see test_model_registry).
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

import psycopg
import pytest
from sqlalchemy import text


def _postgres_reachable() -> bool:
    url = os.environ.get("DATABASE_URL", "postgresql://harness:harness@localhost:5432/harness")
    sync_url = url.replace("postgresql+asyncpg://", "postgresql://", 1)
    try:
        with psycopg.connect(sync_url, connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _postgres_reachable(),
    reason="Postgres unreachable — start it with `docker compose up -d postgres`",
)

_NAME = "import-test-skill"


def _sync(coro: Coroutine[Any, Any, Any]) -> Any:
    from harness.db import get_engine

    get_engine.cache_clear()
    return asyncio.run(coro)


@pytest.fixture(scope="module", autouse=True)
def _migrated():
    from harness.migrate import run as run_migrations

    _sync(run_migrations())
    yield
    from harness.db import transaction

    async def _cleanup() -> None:
        async with transaction() as conn:
            await conn.execute(text("DELETE FROM skills WHERE name = :n"), {"n": _NAME})

    _sync(_cleanup())


def _write_folder(root: Path, sid: str) -> None:
    folder = root / "me" / sid
    (folder / "references").mkdir(parents=True, exist_ok=True)
    (folder / "SKILL.md").write_text(
        "---\nname: import-test-skill\ndescription: legacy\nversion: 1.0.0\n---\n\n"
        "# Imported body\n",
        encoding="utf-8",
    )
    (folder / "references" / "note.md").write_text("legacy asset", encoding="utf-8")


def test_import_then_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HARNESS_SKILLS_ROOT", str(tmp_path))

    async def _body() -> None:
        from harness.db import connection, transaction
        from harness.skill_import import import_legacy_skill_folders

        async with transaction() as conn:
            sid = (
                await conn.execute(
                    text(
                        "INSERT INTO skills (owner_id, name, description, version, body) "
                        "VALUES ('me', :n, 'legacy', '1.0.0', '') "
                        "ON CONFLICT (owner_id, name) DO UPDATE SET body = '' "
                        "RETURNING id::text"
                    ),
                    {"n": _NAME},
                )
            ).scalar_one()

        _write_folder(tmp_path, sid)
        await import_legacy_skill_folders()

        async with connection() as conn:
            body = (
                await conn.execute(text("SELECT body FROM skills WHERE id = :id"), {"id": sid})
            ).scalar_one()
            assets = (
                await conn.execute(
                    text("SELECT path, content FROM skill_assets WHERE skill_id = :id"),
                    {"id": sid},
                )
            ).mappings().all()
        assert "Imported body" in body
        assert {a["path"]: a["content"] for a in assets} == {"references/note.md": "legacy asset"}

        # Second run is a no-op (body is non-empty now → row skipped).
        await import_legacy_skill_folders()
        async with connection() as conn:
            count = (
                await conn.execute(
                    text("SELECT COUNT(*) FROM skill_assets WHERE skill_id = :id"), {"id": sid}
                )
            ).scalar_one()
        assert count == 1

    _sync(_body())
