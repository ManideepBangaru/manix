"""Skill folder reader + load-mode dispatch.

A skill is a folder under ``data/skills/<owner_id>/<skill_id>/`` containing:
  - SKILL.md  : YAML frontmatter (name, description, version) + markdown body
  - optional asset files / sub-folders (references/, scripts/, …)

Two load modes (per ``agent_skills.load_mode``):
  - ``always``       : body appended to deepagent instructions; assets preloaded into VFS
  - ``discoverable`` : registered as ``load_skill_<name>`` tool; body+assets fetched on call
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from langchain_core.tools import StructuredTool
from pydantic import BaseModel

from harness.config import get_settings


@dataclass
class LoadedSkill:
    name: str
    description: str
    version: str
    body: str
    assets: dict[str, str] = field(default_factory=dict)  # relative path -> text contents


def _skill_dir(owner_id: str, skill_id: str) -> Path:
    return get_settings().skills_root / owner_id / skill_id


def write_skill_folder(
    owner_id: str,
    skill_id: str,
    *,
    name: str,
    description: str,
    version: str,
    body: str,
    assets: dict[str, str] | None = None,
) -> Path:
    """Persist a skill to disk. Filesystem is the source of truth."""
    folder = _skill_dir(owner_id, skill_id)
    folder.mkdir(parents=True, exist_ok=True)
    frontmatter = yaml.safe_dump(
        {"name": name, "description": description, "version": version},
        sort_keys=False,
    )
    skill_md = f"---\n{frontmatter}---\n\n{body.lstrip()}\n"
    (folder / "SKILL.md").write_text(skill_md, encoding="utf-8")

    for rel, content in (assets or {}).items():
        target = folder / rel
        if not target.resolve().is_relative_to(folder.resolve()):
            raise ValueError(f"asset path escapes skill folder: {rel}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return folder


def delete_skill_folder(owner_id: str, skill_id: str) -> None:
    folder = _skill_dir(owner_id, skill_id)
    if not folder.exists():
        return
    for child in sorted(folder.rglob("*"), reverse=True):
        if child.is_file():
            child.unlink()
        elif child.is_dir():
            child.rmdir()
    folder.rmdir()


def load_skill(owner_id: str, skill_id: str) -> LoadedSkill:
    folder = _skill_dir(owner_id, skill_id)
    skill_md = folder / "SKILL.md"
    if not skill_md.exists():
        raise FileNotFoundError(f"SKILL.md missing at {skill_md}")
    raw = skill_md.read_text(encoding="utf-8")

    name, description, version, body = _parse_frontmatter(raw)

    assets: dict[str, str] = {}
    for path in folder.rglob("*"):
        if not path.is_file() or path.name == "SKILL.md":
            continue
        rel = str(path.relative_to(folder))
        try:
            assets[rel] = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            # binary asset — skip; deepagent VFS is text-only
            continue
    return LoadedSkill(
        name=name, description=description, version=version, body=body, assets=assets
    )


def _parse_frontmatter(raw: str) -> tuple[str, str, str, str]:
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


class _LoadSkillArgs(BaseModel):
    pass  # discoverable load takes no args — invoking the tool is the trigger


def build_skill_bundle(
    owner_id: str,
    assignments: list[tuple[str, str]],  # (skill_id, load_mode)
) -> SkillBundle:
    appendix_parts: list[str] = []
    initial_files: dict[str, str] = {}
    tools: list[StructuredTool] = []

    for skill_id, load_mode in assignments:
        skill = load_skill(owner_id, skill_id)
        if load_mode == "always":
            appendix_parts.append(_render_always(skill))
            for rel, content in skill.assets.items():
                # Namespace VFS paths so multiple skills don't collide.
                initial_files[f"skills/{skill.name}/{rel}"] = content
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
