"""Skill rendering + load-mode dispatch.

Skill bodies live in Postgres (``skills.body`` + ``skills.assets`` JSONB), not
on the filesystem — see ADR-0010. The control-plane routes read/write those
columns directly; ``subagent_factory._load_agent_full`` fetches them alongside
the agent config. This module is now pure: it turns already-loaded skills into
a deepagent instruction appendix, VFS seed files, and discoverable tools.

Two load modes (per ``agent_skills.load_mode``):
  - ``always``       : body appended to deepagent instructions; assets preloaded into VFS
  - ``discoverable`` : registered as ``load_skill_<name>`` tool; body+assets fetched on call
"""

from __future__ import annotations

from dataclasses import dataclass, field

from langchain_core.tools import StructuredTool
from pydantic import BaseModel


@dataclass
class LoadedSkill:
    name: str
    description: str
    version: str
    body: str
    assets: dict[str, str] = field(default_factory=dict)  # relative path -> text contents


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
    skills: list[tuple[LoadedSkill, str]],  # (loaded_skill, load_mode)
) -> SkillBundle:
    """Assemble the bundle from already-loaded skills (bodies from the DB)."""
    appendix_parts: list[str] = []
    initial_files: dict[str, str] = {}
    tools: list[StructuredTool] = []

    for skill, load_mode in skills:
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
