"""Pydantic schema sanity checks."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from harness.models import AgentConfigCreate, Provider, SkillCreate, Visibility


def test_agent_config_create_defaults() -> None:
    cfg = AgentConfigCreate(
        name="movie-rec",
        provider=Provider.anthropic,
        model="claude-haiku-4-5-20251001",
    )
    assert cfg.visibility is Visibility.private
    assert cfg.subagent_enabled is True
    assert cfg.require_tool_approval is False


def test_skill_create_requires_body() -> None:
    with pytest.raises(ValidationError):
        SkillCreate(name="x", description="y", version="1")  # type: ignore[call-arg]
