"""Unit tests for the supervisor's post-turn extract hook (Step 6 / ADR-0006).

`_trailing_transcript_for_extract` and `_schedule_post_turn_extract` are
pure-ish helpers we can pin without a live LLM. The full DoD path runs
under `apps/memory-server/scripts/verify.py --step6` against a real
memory server; this file covers the harness-side wiring so a fire-and-
forget regression doesn't fail silently in production.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from harness import memory_client, supervisor


def test_trailing_transcript_drops_system_and_tool_messages() -> None:
    """`_trailing_transcript_for_extract` filters to user + assistant only.

    System and tool messages carry no user assertions worth extracting
    (ADR-0006 + the extractor's prompt only learns from durable user
    statements). The helper enforces this at the harness boundary so the
    memory server doesn't need a second pass to scrub.
    """
    msgs = [
        SystemMessage(id="sys-1", content="ignore me"),
        HumanMessage(id="u-1", content="I prefer Vim."),
        AIMessage(id="a-1", content="Noted."),
        ToolMessage(id="t-1", content="tool output", tool_call_id="x"),
        HumanMessage(id="u-2", content="Actually, Helix now."),
    ]
    out = supervisor._trailing_transcript_for_extract(msgs)
    assert [m["id"] for m in out] == ["u-1", "a-1", "u-2"]
    assert [m["role"] for m in out] == ["user", "assistant", "user"]


def test_trailing_transcript_caps_at_max_messages() -> None:
    """Long histories get capped — the extractor's cursor handles real slicing."""
    msgs = [HumanMessage(id=f"u-{i}", content=f"msg {i}") for i in range(50)]
    out = supervisor._trailing_transcript_for_extract(msgs, max_messages=10)
    assert len(out) == 10
    # Trailing slice: last 10 ids.
    assert [m["id"] for m in out] == [f"u-{i}" for i in range(40, 50)]


def test_trailing_transcript_handles_list_content_blocks() -> None:
    """Anthropic-style multimodal content (`list[dict]`) joins text parts.

    Without this branch a message whose `.content` is a list of dicts
    (the normal Anthropic shape for any tool-use turn) would stringify
    via `str(list)` and ship `"[{'type': 'text', ...}]"` to the LLM.
    """
    msgs = [
        HumanMessage(
            id="u-1",
            content=[
                {"type": "text", "text": "Hello, "},
                {"type": "text", "text": "world."},
            ],
        ),
    ]
    out = supervisor._trailing_transcript_for_extract(msgs)
    assert out == [{"id": "u-1", "role": "user", "content": "Hello, world."}]


def test_trailing_transcript_skips_empty_content() -> None:
    """Whitespace-only messages don't go to the extractor."""
    msgs = [
        HumanMessage(id="u-1", content="   "),
        HumanMessage(id="u-2", content="real content"),
    ]
    out = supervisor._trailing_transcript_for_extract(msgs)
    assert [m["id"] for m in out] == ["u-2"]


@pytest.mark.asyncio
async def test_schedule_post_turn_extract_is_noop_without_thread_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No thread id ⇒ no trigger fires (the extractor cursor needs one)."""
    calls: list[tuple[str, ...]] = []

    async def fake_trigger(**kwargs: Any) -> dict[str, Any]:
        calls.append(("called", kwargs.get("thread_id", "")))
        return {"skipped": True}

    monkeypatch.setattr(supervisor, "trigger_extract", fake_trigger)
    supervisor._schedule_post_turn_extract(
        user_id="me",
        thread_id="",
        messages=[HumanMessage(id="u-1", content="hi")],
    )
    # `_schedule_post_turn_extract` is sync; yield once so any errant Task
    # would have a chance to start before we assert no call happened.
    await asyncio.sleep(0)
    assert calls == []


@pytest.mark.asyncio
async def test_schedule_post_turn_extract_fires_with_thread_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Happy path: the create_task wraps `trigger_extract` with our payload."""
    seen: dict[str, Any] = {}
    done = asyncio.Event()

    async def fake_trigger(**kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        done.set()
        return {"inserted_ids": [], "superseded_ids": [], "skipped": True}

    monkeypatch.setattr(supervisor, "trigger_extract", fake_trigger)
    supervisor._schedule_post_turn_extract(
        user_id="me",
        thread_id="thread-xyz",
        messages=[HumanMessage(id="u-1", content="I use Linux at home.")],
    )
    # The task is fire-and-forget on the running loop; wait for it.
    await asyncio.wait_for(done.wait(), timeout=1.0)
    assert seen["user_id"] == "me"
    assert seen["thread_id"] == "thread-xyz"
    assert seen["transcript"] == [
        {"id": "u-1", "role": "user", "content": "I use Linux at home."}
    ]


@pytest.mark.asyncio
async def test_trigger_extract_returns_skip_on_empty_input() -> None:
    """`trigger_extract` short-circuits without hitting the MCP layer."""
    result = await memory_client.trigger_extract(
        user_id="me", thread_id="", transcript=[]
    )
    assert result == {"skipped": True, "skip_reason": "harness_empty_input"}


@pytest.mark.asyncio
async def test_trigger_extract_invalidates_cache_when_facts_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """prepare → (default-model LLM) → apply; cache invalidated on a change.

    The LLM runs in the harness now (ADR-0006 amendment / v1.9): the memory
    server exposes prepare_extraction + apply_extraction, and the extraction
    itself goes through the user's default model (stubbed here). Cache
    invalidation on inserted/superseded ids is load-bearing for the DoD.
    """

    class _PrepareTool:
        name = "prepare_extraction"

        async def ainvoke(self, args: dict[str, Any]) -> dict[str, Any]:
            assert args["thread_id"] == "t-1"
            return {
                "skipped": False,
                "skip_reason": None,
                "source": "thread:t-1:up_to_msg:u-1",
                "source_label": "thread transcript slice",
                "source_text": "User: I use Linux at home.",
                "existing_facts": [],
            }

    class _ApplyTool:
        name = "apply_extraction"
        seen: dict[str, Any] = {}

        async def ainvoke(self, args: dict[str, Any]) -> dict[str, Any]:
            _ApplyTool.seen = args
            return {
                "inserted_ids": ["new-1"],
                "superseded_ids": [],
                "skipped": False,
                "skip_reason": None,
            }

    class _FakeClient:
        async def get_tools(self, *, server_name: str) -> list[Any]:
            assert server_name == "memory"
            return [_PrepareTool(), _ApplyTool()]

    async def fake_get_client() -> _FakeClient:
        return _FakeClient()

    async def fake_run_extraction(**kwargs: Any) -> dict[str, Any]:
        assert kwargs["user_id"] == "me"
        assert kwargs["source_text"] == "User: I use Linux at home."
        return {
            "new_facts": [{"fact": "The user uses Linux at home.", "confidence": 0.9, "scope": "global"}],
            "supersedes": [],
        }

    invalidated_for: list[str] = []
    original_invalidate = memory_client.invalidate

    def track_invalidate(user_id: str | None = None) -> None:
        if user_id is not None:
            invalidated_for.append(user_id)
        original_invalidate(user_id)

    from harness import memory_extract

    monkeypatch.setattr(memory_client, "_get_client", fake_get_client)
    monkeypatch.setattr(memory_client, "invalidate", track_invalidate)
    monkeypatch.setattr(memory_extract, "run_extraction", fake_run_extraction)

    payload = await memory_client.trigger_extract(
        user_id="me",
        thread_id="t-1",
        transcript=[{"id": "u-1", "role": "user", "content": "I use Linux at home."}],
    )
    assert payload["inserted_ids"] == ["new-1"]
    assert invalidated_for == ["me"]
    # apply got the LLM's facts + the prepare cursor.
    assert _ApplyTool.seen["source"] == "thread:t-1:up_to_msg:u-1"
    assert _ApplyTool.seen["new_facts"][0]["fact"] == "The user uses Linux at home."


@pytest.mark.asyncio
async def test_trigger_extract_skips_when_prepare_skips(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A prepare guard-hit short-circuits before the LLM / apply."""

    class _PrepareTool:
        name = "prepare_extraction"

        async def ainvoke(self, _args: dict[str, Any]) -> dict[str, Any]:
            return {"skipped": True, "skip_reason": "too_few_new_messages"}

    class _ApplyTool:
        name = "apply_extraction"

        async def ainvoke(self, _args: dict[str, Any]) -> dict[str, Any]:
            raise AssertionError("apply must not be called when prepare skips")

    class _FakeClient:
        async def get_tools(self, *, server_name: str) -> list[Any]:
            return [_PrepareTool(), _ApplyTool()]

    async def fake_get_client() -> _FakeClient:
        return _FakeClient()

    monkeypatch.setattr(memory_client, "_get_client", fake_get_client)
    payload = await memory_client.trigger_extract(
        user_id="me",
        thread_id="t-1",
        transcript=[{"id": "u-1", "role": "user", "content": "hi"}],
    )
    assert payload == {"skipped": True, "skip_reason": "too_few_new_messages"}
