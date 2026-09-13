"""build_skill_bundle — pure composition over loaded skills (no DB, ADR-0011)."""

from __future__ import annotations

import pytest

from harness.skill_loader import LoadedSkill, build_skill_bundle


def _skill(name: str, body: str, assets: dict[str, str] | None = None) -> LoadedSkill:
    return LoadedSkill(
        name=name,
        description=f"{name} description",
        version="1.0.0",
        body=body,
        assets=assets or {},
    )


def test_build_bundle_always_vs_discoverable() -> None:
    bundle = build_skill_bundle(
        [
            (_skill("always-skill", "rule: be terse", {"refs/r.md": "ref body"}), "always"),
            (_skill("disc-skill", "rule: be verbose"), "discoverable"),
        ]
    )

    assert "be terse" in bundle.instruction_appendix
    assert "be verbose" not in bundle.instruction_appendix
    # 'always' assets are namespaced into the VFS by skill name.
    # Absolute: deepagents' state backend treats the VFS as absolute paths
    # (`ls("/")` prefix-matches on "/"), so relative keys were invisible to the
    # agent even when they loaded.
    assert bundle.initial_files["/skills/always-skill/refs/r.md"] == "ref body"
    assert len(bundle.discoverable_tools) == 1
    assert bundle.discoverable_tools[0].name == "load_skill_disc_skill"


def test_empty_assignments_is_empty_bundle() -> None:
    bundle = build_skill_bundle([])
    assert bundle.instruction_appendix == ""
    assert bundle.initial_files == {}
    assert bundle.discoverable_tools == []


def test_unknown_load_mode_raises() -> None:
    with pytest.raises(ValueError):
        build_skill_bundle([(_skill("x", "y"), "bogus")])


def test_discoverable_tool_lists_assets() -> None:
    bundle = build_skill_bundle(
        [(_skill("d", "body text", {"a.md": "aaa"}), "discoverable")]
    )
    tool = bundle.discoverable_tools[0]
    # No VFS seeding for discoverable skills.
    assert bundle.initial_files == {}
    out = tool.func()  # type: ignore[attr-defined]
    assert "body text" in out
    assert "a.md" in out


def test_seed_files_produces_the_shape_deepagents_reads() -> None:
    """The VFS state key is `dict[str, FileData]`, not `dict[str, str]`.

    The old `_attach_initial_files` monkeypatch wrote bare strings, so even the
    one code path that reached it (the Test panel's `ainvoke`) was writing a
    shape `StateBackend` cannot read — it does `fd.get("content")`.
    """
    from harness.subagent_factory import seed_files

    out = seed_files({"/skills/s/a.md": "body"})

    entry = out["files"]["/skills/s/a.md"]
    assert entry["content"] == "body"
    assert entry["encoding"] == "utf-8"
    assert "created_at" in entry and "modified_at" in entry


def test_seed_files_is_empty_for_no_assets() -> None:
    """Must contribute no `files` key at all, or it would clobber existing state."""
    from harness.subagent_factory import seed_files

    assert seed_files({}) == {}
