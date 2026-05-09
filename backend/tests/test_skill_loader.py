"""Skill folder I/O — happy-path tests, no DB required."""

from __future__ import annotations

import pytest

from harness.skill_loader import (
    build_skill_bundle,
    delete_skill_folder,
    load_skill,
    write_skill_folder,
)


def test_write_then_load_roundtrip() -> None:
    write_skill_folder(
        "me",
        "skill-1",
        name="movie-taste",
        description="The user's movie preferences",
        version="1.0.0",
        body="Prefers slow cinema. No horror.",
        assets={"references/canon.md": "# Canon\n- Tarkovsky"},
    )
    loaded = load_skill("me", "skill-1")
    assert loaded.name == "movie-taste"
    assert loaded.description == "The user's movie preferences"
    assert loaded.version == "1.0.0"
    assert "slow cinema" in loaded.body
    assert loaded.assets["references/canon.md"].startswith("# Canon")


def test_missing_skill_md_raises() -> None:
    with pytest.raises(FileNotFoundError):
        load_skill("me", "does-not-exist")


def test_build_bundle_always_vs_discoverable() -> None:
    write_skill_folder(
        "me", "s-always",
        name="always-skill",
        description="loaded into every prompt",
        version="1",
        body="rule: be terse",
        assets={"refs/r.md": "ref body"},
    )
    write_skill_folder(
        "me", "s-disc",
        name="disc-skill",
        description="loaded on demand",
        version="1",
        body="rule: be verbose",
    )

    bundle = build_skill_bundle(
        "me",
        [("s-always", "always"), ("s-disc", "discoverable")],
    )

    assert "be terse" in bundle.instruction_appendix
    assert "be verbose" not in bundle.instruction_appendix
    assert "skills/always-skill/refs/r.md" in bundle.initial_files
    assert len(bundle.discoverable_tools) == 1
    assert bundle.discoverable_tools[0].name == "load_skill_disc_skill"


def test_delete_skill_folder() -> None:
    write_skill_folder(
        "me", "s-del",
        name="del", description="x", version="1", body="bye",
    )
    delete_skill_folder("me", "s-del")
    with pytest.raises(FileNotFoundError):
        load_skill("me", "s-del")
