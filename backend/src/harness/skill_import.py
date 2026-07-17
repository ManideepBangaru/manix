"""One-time backfill of legacy on-disk skill folders into the DB (ADR-0011).

Before migration 005, skills lived under ``data/skills/<owner>/<skill_id>/``
with the DB holding only an index. 005 adds ``skills.body`` + ``skill_assets``;
this module imports any pre-existing folder content into those rows.

Runs in the lifespan right after migrations — the same "runs everywhere the
app runs" guarantee as seeding, so docker-compose, ``langgraph dev`` and tests
all get backfilled with no extra operator step. Idempotent: a skill is imported
only while its row still has ``body = ''`` (the 005 default) and a SKILL.md
exists on disk. Never fails the boot.
"""

from __future__ import annotations

import os
from pathlib import Path

from sqlalchemy import text

from harness.db import transaction
from harness.logging_setup import get_logger
from harness.skill_loader import parse_frontmatter

log = get_logger(__name__)


def _legacy_root() -> Path:
    # Same location the pre-005 code used: env override, else backend/data/skills.
    override = os.environ.get("HARNESS_SKILLS_ROOT")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "data" / "skills"


async def import_legacy_skill_folders() -> None:
    """Import any on-disk skill content for rows that haven't been imported."""
    root = _legacy_root()
    if not root.exists():
        return  # fresh install — nothing to import

    try:
        imported = 0
        async with transaction() as conn:
            rows = (
                await conn.execute(
                    text(
                        "SELECT id::text AS id, owner_id, name FROM skills "
                        "WHERE body = ''"
                    )
                )
            ).mappings().all()

            for row in rows:
                folder = root / row["owner_id"] / row["id"]
                skill_md = folder / "SKILL.md"
                if not skill_md.exists():
                    continue
                try:
                    raw = skill_md.read_text(encoding="utf-8")
                    _name, _desc, _ver, body = parse_frontmatter(raw)
                except (OSError, ValueError) as exc:
                    log.warning("skill_import.parse_failed", skill_id=row["id"], error=str(exc))
                    continue

                await conn.execute(
                    text("UPDATE skills SET body = :b WHERE id = :id"),
                    {"b": body, "id": row["id"]},
                )

                for path in folder.rglob("*"):
                    if not path.is_file() or path.name == "SKILL.md":
                        continue
                    rel = str(path.relative_to(folder))
                    try:
                        content = path.read_text(encoding="utf-8")
                    except (OSError, UnicodeDecodeError):
                        log.warning("skill_import.binary_skipped", skill_id=row["id"], path=rel)
                        continue
                    await conn.execute(
                        text(
                            "INSERT INTO skill_assets (skill_id, path, content) "
                            "VALUES (:s, :p, :c) ON CONFLICT (skill_id, path) DO NOTHING"
                        ),
                        {"s": row["id"], "p": rel, "c": content},
                    )
                imported += 1
        if imported:
            log.info("skill_import.done", count=imported, root=str(root))
    except Exception as exc:  # noqa: BLE001 — backfill must never block boot
        log.warning("skill_import.failed", error=str(exc))
