"""Skill reader (DB-backed) + load-mode dispatch.

Skills live entirely in Postgres now (ADR-0011): the markdown body in
``skills.body`` and any asset files as ``skill_assets`` rows. This module
reads them and turns an agent's attached skills into what the deepagent
factory needs.

Two load modes (per ``agent_skills.load_mode``):
  - ``always``       : body appended to deepagent instructions; assets preloaded into VFS
  - ``discoverable`` : registered as ``load_skill_<name>`` tool; body+assets fetched on call

``build_skill_bundle`` is a pure function over already-loaded skills — no I/O —
so the subagent factory fetches once (in its open connection) and composes
without further round-trips.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml
from langchain_core.tools import StructuredTool
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


@dataclass
class LoadedSkill:
    name: str
    description: str
    version: str
    body: str
    assets: dict[str, str] = field(default_factory=dict)  # relative path -> text contents


# ---------------------------------------------------------------------------
# DB readers
# ---------------------------------------------------------------------------


async def fetch_skill(conn: AsyncConnection, owner_id: str, skill_id: str) -> LoadedSkill:
    """Load a single skill (body + assets). Raises LookupError if absent."""
    row = (
        await conn.execute(
            text(
                "SELECT name, description, version, body "
                "FROM skills WHERE id = :id AND owner_id = :u"
            ),
            {"id": skill_id, "u": owner_id},
        )
    ).mappings().first()
    if row is None:
        raise LookupError(f"skill {skill_id} not found for owner {owner_id}")
    assets = await _fetch_assets(conn, [skill_id])
    return LoadedSkill(
        name=row["name"],
        description=row["description"],
        version=row["version"],
        body=row["body"],
        assets=assets.get(skill_id, {}),
    )


async def fetch_skills_for_agent(
    conn: AsyncConnection, agent_id: str
) -> list[tuple[LoadedSkill, str]]:
    """Return ``[(skill, load_mode)]`` for every skill attached to an agent."""
    rows = (
        await conn.execute(
            text(
                "SELECT s.id::text AS id, s.name, s.description, s.version, "
                "s.body, a.load_mode "
                "FROM agent_skills a JOIN skills s ON s.id = a.skill_id "
                "WHERE a.agent_id = :id ORDER BY s.name"
            ),
            {"id": agent_id},
        )
    ).mappings().all()
    if not rows:
        return []
    assets = await _fetch_assets(conn, [r["id"] for r in rows])
    result: list[tuple[LoadedSkill, str]] = []
    for r in rows:
        skill = LoadedSkill(
            name=r["name"],
            description=r["description"],
            version=r["version"],
            body=r["body"],
            assets=assets.get(r["id"], {}),
        )
        result.append((skill, r["load_mode"]))
    return result


async def _fetch_assets(
    conn: AsyncConnection, skill_ids: list[str]
) -> dict[str, dict[str, str]]:
    if not skill_ids:
        return {}
    rows = (
        await conn.execute(
            text(
                "SELECT skill_id::text AS skill_id, path, content "
                "FROM skill_assets WHERE skill_id::text = ANY(:ids)"
            ).bindparams(ids=skill_ids),
        )
    ).mappings().all()
    out: dict[str, dict[str, str]] = {}
    for r in rows:
        out.setdefault(r["skill_id"], {})[r["path"]] = r["content"]
    return out


def parse_frontmatter(raw: str) -> tuple[str, str, str, str]:
    """Parse a SKILL.md string → (name, description, version, body).

    Retained for the one-time legacy folder backfill (harness.skill_import).
    """
    if not raw.startswith("---"):
        raise ValueError("SKILL.md must start with YAML frontmatter (---)")
    parts = raw.split("---", 2)
    if len(parts) < 3:
        raise ValueError("SKILL.md frontmatter not terminated")
    fm_text, body = parts[1], parts[2]
    fm: Any = yaml.safe_load(fm_text) or {}
    if not isinstance(fm, dict):
        raise ValueError("SKILL.md frontmatter must be a YAML mapping")
    try:
        return (
            str(fm["name"]),
            str(fm.get("description", "")),
            str(fm.get("version", "1.0.0")),
            body.lstrip("\n"),
        )
    except KeyError as e:
        raise ValueError(f"SKILL.md frontmatter missing key: {e.args[0]}") from e


# ---------------------------------------------------------------------------
# Build instructions / tools / files for a deepagent given its attached skills
# ---------------------------------------------------------------------------


@dataclass
class SkillBundle:
    """What a subagent factory needs to wire skills into a deepagent."""

    instruction_appendix: str  # joined bodies of all 'always' skills
    initial_files: dict[str, str]  # virtual-filesystem seed
    discoverable_tools: list[StructuredTool]


#: Root of the skills namespace inside the deepagent virtual filesystem.
#: Absolute — see the note in ``build_skill_bundle``.
SKILLS_VFS_ROOT = "/skills"


class _LoadSkillArgs(BaseModel):
    pass  # discoverable load takes no args — invoking the tool is the trigger


def build_skill_bundle(assignments: list[tuple[LoadedSkill, str]]) -> SkillBundle:
    """Pure: compose already-loaded skills into a bundle (no DB access)."""
    appendix_parts: list[str] = []
    initial_files: dict[str, str] = {}
    tools: list[StructuredTool] = []

    for skill, load_mode in assignments:
        if load_mode == "always":
            appendix_parts.append(_render_always(skill))
            for rel, content in skill.assets.items():
                # Namespaced AND absolute. deepagents' state backend treats the
                # virtual filesystem as absolute paths — `ls("/")` prefix-matches
                # on "/" — so the old relative `skills/<name>/<rel>` keys were
                # invisible to the agent even when they did load.
                initial_files[f"{SKILLS_VFS_ROOT}/{skill.name}/{rel}"] = content
        elif load_mode == "discoverable":
            tools.append(_make_discoverable_tool(skill))
        else:
            raise ValueError(f"unknown load_mode: {load_mode}")

    return SkillBundle(
        instruction_appendix="\n\n".join(appendix_parts),
        initial_files=initial_files,
        discoverable_tools=tools,
    )


def _render_always(skill: LoadedSkill) -> str:
    return (
        f"## Skill: {skill.name} (v{skill.version})\n"
        f"{skill.description}\n\n"
        f"{skill.body.strip()}"
    )


def _make_discoverable_tool(skill: LoadedSkill) -> StructuredTool:
    safe = skill.name.replace(" ", "_").replace("-", "_")
    description = (
        f"Load the '{skill.name}' skill into context. {skill.description} "
        f"Call this when the user's request matches this skill's domain."
    )

    def _run() -> str:
        body = _render_always(skill)
        if skill.assets:
            body += "\n\n## Assets\n" + "\n".join(f"- {p}" for p in skill.assets)
        return body

    return StructuredTool.from_function(
        func=_run,
        name=f"load_skill_{safe}",
        description=description,
        args_schema=_LoadSkillArgs,
    )
