"""The Activity Panel transcript must stay small — it is cumulative state.

``subagent_finished.transcript`` lands in ``activity_log``, which is cumulative
for the life of a thread (ADR-0001: the panel rehydrates prior turns on reload
and time-travel). Every ``values`` stream event ships the whole of it, and the
browser re-parses and re-reduces it on each update. Anything carried here is
paid for on every update of every later turn.

The frontend's only consumer is ``extractToolsFromTranscript``, which reads
exactly ``role`` and ``tool_calls``. These tests pin that contract so message
bodies can't drift back in.
"""

from __future__ import annotations

import json
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from harness.subagent_dispatch import (
    _TRANSCRIPT_MAX_ARG_CHARS,
    _cap_args,
    _project_message,
    _serialize_transcript,
)


def test_projection_carries_no_message_body() -> None:
    m = AIMessage(content="Here are three films you might enjoy tonight …")

    out = _project_message(m)

    assert "content" not in out, "message bodies must not reach the panel"
    assert out == {"role": "ai"}


def test_projection_keeps_what_the_panel_actually_renders() -> None:
    m = AIMessage(
        content="thinking out loud",
        tool_calls=[{"name": "web_search", "args": {"q": "best films 2026"}, "id": "tc-1"}],
    )

    out = _project_message(m)

    assert out["role"] == "ai"
    assert out["tool_calls"] == [
        {"id": "tc-1", "name": "web_search", "args": {"q": "best films 2026"}}
    ]
    assert "content" not in out


def test_tool_result_bodies_are_dropped_too() -> None:
    m = ToolMessage(content="<40kb of scraped HTML>", tool_call_id="tc-1", name="http_get")

    out = _project_message(m)

    assert out == {"role": "tool", "name": "http_get", "tool_call_id": "tc-1"}


def test_small_args_pass_through_unchanged() -> None:
    args = {"q": "best films 2026", "limit": 5}
    assert _cap_args(args) == args


def test_oversized_args_degrade_to_a_truncated_string() -> None:
    """deepagents' ``write_file`` puts whole file bodies in args."""
    args = {"path": "/notes.md", "content": "x" * 50_000}

    capped = _cap_args(args)

    assert isinstance(capped, str), "oversized args become a preview string"
    assert len(capped) <= _TRANSCRIPT_MAX_ARG_CHARS + 1  # +1 for the ellipsis
    assert capped.startswith('{"path": "/notes.md"')


def test_projected_transcript_is_orders_of_magnitude_smaller() -> None:
    """The whole point: bound what accumulates in cumulative thread state.

    Models a realistic worst case — a subagent that wrote a large file and
    produced long answers — and checks the projected payload is tiny.
    """
    msgs: list[Any] = [HumanMessage(content="task")]
    for i in range(40):
        msgs.append(
            AIMessage(
                content="A long answer paragraph. " * 200,  # ~5 KB each
                tool_calls=[
                    {
                        "name": "write_file",
                        "args": {"path": f"/n{i}.md", "content": "y" * 20_000},
                        "id": f"tc-{i}",
                    }
                ],
            )
        )
        msgs.append(ToolMessage(content="z" * 20_000, tool_call_id=f"tc-{i}", name="write_file"))

    raw_bytes = sum(len(str(getattr(m, "content", ""))) for m in msgs)
    projected, truncated = _serialize_transcript(msgs)
    projected_bytes = len(json.dumps(projected))

    assert not truncated  # 80 messages, under the 120 cap
    # Every tool call still surfaces — the panel loses nothing it renders.
    assert sum(len(p.get("tool_calls", [])) for p in projected) == 40
    assert projected_bytes < raw_bytes / 50, (
        f"projected {projected_bytes:,}B vs {raw_bytes:,}B of message bodies"
    )
    # Absolute ceiling matters more than the ratio: this is cumulative state, so
    # it has to stay small in bytes, not merely smaller than it used to be.
    assert projected_bytes < 20_000, f"{projected_bytes:,}B is too much to accumulate"
