"""Skill rendering — pure build_skill_bundle over DB-loaded skills (ADR-0010).

Bodies live in Postgres now; skill_loader is a pure renderer, so these tests
need no filesystem and no DB — they pass already-loaded skills directly.
"""

from __future__ import annotations

import pytest

from harness.skill_loader import LoadedSkill, build_skill_bundle


def _skill(name: str, body: str, **kw: object) -> LoadedSkill:
    return LoadedSkill(
        name=name,
        description=kw.get("description", "desc"),  # type: ignore[arg-type]
        version=kw.get("version", "1.0.0"),  # type: ignore[arg-type]
        body=body,
        assets=kw.get("assets", {}),  # type: ignore[arg-type]
    )


def test_build_bundle_always_vs_discoverable() -> None:
    always = _skill(
        "always-skill",
        "rule: be terse",
        description="loaded into every prompt",
        assets={"refs/r.md": "ref body"},
    )
    disc = _skill("disc-skill", "rule: be verbose", description="loaded on demand")

    bundle = build_skill_bundle([(always, "always"), (disc, "discoverable")])

    assert "be terse" in bundle.instruction_appendix
    assert "be verbose" not in bundle.instruction_appendix
    assert "skills/always-skill/refs/r.md" in bundle.initial_files
    assert len(bundle.discoverable_tools) == 1
    assert bundle.discoverable_tools[0].name == "load_skill_disc_skill"


def test_always_skill_renders_metadata() -> None:
    bundle = build_skill_bundle(
        [(_skill("movie-taste", "Prefers slow cinema.", version="2.1"), "always")]
    )
    assert "## Skill: movie-taste (v2.1)" in bundle.instruction_appendix
    assert "slow cinema" in bundle.instruction_appendix


def test_unknown_load_mode_raises() -> None:
    with pytest.raises(ValueError):
        build_skill_bundle([(_skill("x", "y"), "sometimes")])
