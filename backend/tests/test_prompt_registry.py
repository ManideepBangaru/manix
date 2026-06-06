"""Prompt registry — pure helpers (no DB). Resolution + override behaviour are
covered against Postgres by the /prompts route tests in test_routes.py."""

from __future__ import annotations

from harness.prompt_registry import format_prompt


def test_format_prompt_substitutes_registry_placeholder() -> None:
    body = "Specialists:\n{registry}\n\nExample: {{\"mode\": \"chitchat\"}}"
    out = format_prompt(body, registry="  - movie-agent: picks films")
    assert "- movie-agent: picks films" in out
    # Escaped braces in JSON examples survive as literal braces.
    assert '{"mode": "chitchat"}' in out
    assert "{registry}" not in out
