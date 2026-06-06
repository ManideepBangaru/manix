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


def _parse_frontmatter(raw: str) -> str:
    """Return the markdown body (sans YAML frontmatter) from a SKILL.md file."""
    if not raw.startswith("---"):
        return raw.lstrip("\n")
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return raw.lstrip("\n")
    # Validate the frontmatter parses (ignored — DB already has name/desc/version).
    yaml.safe_load(parts[1])
    return parts[2].lstrip("\n")


def _read_skill_folder(folder: Path) -> tuple[str, dict[str, str]]:
    skill_md = folder / "SKILL.md"
    body = _parse_frontmatter(skill_md.read_text(encoding="utf-8"))
    assets: dict[str, str] = {}
    for path in folder.rglob("*"):
        if not path.is_file() or path.name == "SKILL.md":
            continue
        try:
            assets[str(path.relative_to(folder))] = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # binary asset — VFS is text-only
    return body, assets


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
                body, assets = _read_skill_folder(skill_dir)
                result = await conn.execute(
                    text(
                        "UPDATE skills SET body = :body, assets = CAST(:assets AS JSONB) "
                        "WHERE id = :id AND owner_id = :u"
                    ),
                    {
                        "id": skill_id,
                        "u": owner_id,
                        "body": body,
                        "assets": json.dumps(assets),
                    },
                )
                if result.rowcount:
                    imported += 1
                    log.info("import_skills.row", owner=owner_id, skill_id=skill_id)
                else:
                    log.warning(
                        "import_skills.no_match", owner=owner_id, skill_id=skill_id
                    )
    log.info("import_skills.done", imported=imported)


def _main() -> Any:
    return asyncio.run(run())


if __name__ == "__main__":
    _main()
