"""The per-tool HITL gate must fail closed.

`require_tool_approval` wraps every tool so it interrupts before executing. The
wrapper treated a `None` decision as approval, so a malformed or empty resume
payload ran the very tool the user asked to gate. No client we ship sends None,
and ADR-0013's partial resume maps leave an unanswered branch pending rather
than resuming it with None — so None only ever means "something is wrong".
"""

from __future__ import annotations

from typing import Any

import pytest
from langchain_core.tools import StructuredTool

from harness import subagent_factory


def _echo_tool() -> StructuredTool:
    def echo(value: str) -> str:
        return f"ran:{value}"

    return StructuredTool.from_function(func=echo, name="echo", description="echo it")


@pytest.mark.parametrize("decision", [None, "", {}, "nonsense", 0])
async def test_anything_but_approve_is_a_rejection(
    monkeypatch: pytest.MonkeyPatch, decision: Any
) -> None:
    monkeypatch.setattr(subagent_factory, "interrupt", lambda _payload: decision)
    wrapped = subagent_factory._wrap_tool(_echo_tool(), "movie-agent")

    out = await wrapped.ainvoke({"value": "x"})

    assert out == "User rejected the tool call to echo."


async def test_approve_runs_the_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subagent_factory, "interrupt", lambda _payload: "approve")
    wrapped = subagent_factory._wrap_tool(_echo_tool(), "movie-agent")

    assert await wrapped.ainvoke({"value": "x"}) == "ran:x"


async def test_edit_runs_the_tool_with_edited_args(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        subagent_factory, "interrupt", lambda _payload: {"edit": {"value": "edited"}}
    )
    wrapped = subagent_factory._wrap_tool(_echo_tool(), "movie-agent")

    assert await wrapped.ainvoke({"value": "original"}) == "ran:edited"
