"""One-shot importer: filesystem SKILL.md folders → Postgres ``skills`` rows.

Run once during the deploy that lands ADR-0010 (skill bodies in Postgres):

    uv run python -m harness.import_skills

Reads the legacy layout ``data/skills/<owner_id>/<skill_id>/SKILL.md`` (+ text
assets) and writes ``skills.body`` / ``skills.assets`` for the matching row
(matched by folder name = skill id). Idempotent — re-running overwrites the
same rows with the same content. SQL can't read the filesystem, so this is a
Python command rather than part of migration 005.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import text

from harness.config import get_settings
from harness.db import transaction
from harness.logging_setup import configure_logging, get_logger

log = get_logger(__name__)


def _parse_frontmatter(raw: str) -> tuple[str, str, str, str]:
    """Return (name, description, version, body) from a SKILL.md file."""
    if not raw.startswith("---"):
        return ("", "", "1.0.0", raw.lstrip("\n"))
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return ("", "", "1.0.0", raw.lstrip("\n"))
    fm = yaml.safe_load(parts[1]) or {}
    if not isinstance(fm, dict):
        fm = {}
    return (
        str(fm.get("name", "")),
        str(fm.get("description", "")),
        str(fm.get("version", "1.0.0")),
        parts[2].lstrip("\n"),
    )


def _read_skill_folder(folder: Path) -> tuple[str, str, str, str, dict[str, str]]:
    skill_md = folder / "SKILL.md"
    name, description, version, body = _parse_frontmatter(
        skill_md.read_text(encoding="utf-8")
    )
    assets: dict[str, str] = {}
    for path in folder.rglob("*"):
        if not path.is_file() or path.name == "SKILL.md":
            continue
        try:
            assets[str(path.relative_to(folder))] = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # binary asset — VFS is text-only
    return name, description, version, body, assets


async def run() -> None:
    configure_logging()
    root = get_settings().skills_root
    if not root.exists():
        log.info("import_skills.no_root", root=str(root))
        return

    imported = 0
    async with transaction() as conn:
        for owner_dir in sorted(p for p in root.iterdir() if p.is_dir()):
            owner_id = owner_dir.name
            for skill_dir in sorted(p for p in owner_dir.iterdir() if p.is_dir()):
                skill_id = skill_dir.name
                if not (skill_dir / "SKILL.md").exists():
                    continue
                name, description, version, body, assets = _read_skill_folder(skill_dir)
                # UPSERT by id: fills the body of an existing row, or recreates
                # the row from disk if it's missing (e.g. the DB was reset but
                # the SKILL.md files persisted). Preserves the original skill id
                # so any agent_skills references stay intact. Name/description
                # are NOT overwritten on conflict — avoids a (owner_id, name)
                # unique violation if the row was renamed since.
                await conn.execute(
                    text(
                        "INSERT INTO skills (id, owner_id, name, description, version, body, assets) "
                        "VALUES (CAST(:id AS UUID), :u, :n, :d, :v, :body, CAST(:assets AS JSONB)) "
                        "ON CONFLICT (id) DO UPDATE SET "
                        "  version = EXCLUDED.version, "
                        "  body = EXCLUDED.body, "
                        "  assets = EXCLUDED.assets"
                    ),
                    {
                        "id": skill_id,
                        "u": owner_id,
                        "n": name or skill_id,
                        "d": description,
                        "v": version,
                        "body": body,
                        "assets": json.dumps(assets),
                    },
                )
                imported += 1
                log.info(
                    "import_skills.row", owner=owner_id, skill_id=skill_id, name=name
                )
    log.info("import_skills.done", imported=imported)


def _main() -> Any:
    return asyncio.run(run())


if __name__ == "__main__":
    _main()
