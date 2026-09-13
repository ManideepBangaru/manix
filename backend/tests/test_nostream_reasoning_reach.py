"""ADR-0015 spike, kept as a regression test.

The open question that gated the reasoning work: does a `nostream`-tagged
subagent model reach `stream_mode="messages"` at all? If the tag suppressed the
channel outright there would be nothing to filter reasoning blocks out of, and
capture would have to move to the messages `invoke_subagent` returns.

The answer is a split one, and both halves matter:

  - `nostream` gates the MODEL-level callbacks. `on_chat_model_start` refuses to
    register the run, so `on_llm_new_token` and `on_llm_end` no-op. That is what
    kills token-by-token streaming, which is the whole point of ADR-0001.

  - `on_chain_end` — the NODE finishing — emits every `BaseMessage` in the
    node's state update, and that path has **no `nostream` check**. So the
    complete final `AIMessage` still arrives on the messages channel exactly
    once, carrying its `tool_calls` and its `content_blocks`.

Which means `_emit_message_chunk` sees whole messages, never deltas. Two things
follow: the live tool-call chips work (one event per node completion, not per
token), and reasoning is capturable where it already stands — as a finished
block, which is what ADR-0015 wants to store anyway.

If a LangGraph upgrade ever adds a `nostream` check to `on_chain_end`, this
test fails and the Activity Panel goes quiet — tool chips included.
"""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.graph import START, StateGraph
from langgraph.graph.message import add_messages


class _S(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


def _reply() -> AIMessage:
    # Anthropic's on-the-wire shape. LangChain normalises `thinking` to a
    # standard `reasoning` content block, which is what the panel would read.
    return AIMessage(
        id="ai-1",
        content=[
            {"type": "thinking", "thinking": "Comedy, under 2h.", "signature": "s"},
            {"type": "text", "text": "Try Palm Springs."},
        ],
        tool_calls=[{"name": "web_search", "args": {"q": "comedies"}, "id": "tc-1"}],
        response_metadata={"model_provider": "anthropic"},
    )


def _graph(*, nostream: bool) -> Any:
    model = FakeMessagesListChatModel(responses=[_reply()])
    if nostream:
        model.tags = ["nostream"]

    async def node(state: _S) -> dict[str, Any]:
        return {"messages": [await model.ainvoke(state["messages"])]}

    g = StateGraph(_S)
    g.add_node("n", node)
    g.add_edge(START, "n")
    return g.compile()


async def _messages_events(*, nostream: bool) -> list[Any]:
    out: list[Any] = []
    async for mode, payload in _graph(nostream=nostream).astream(
        {"messages": [HumanMessage(content="hi")]},
        stream_mode=["messages", "values"],
    ):
        if mode == "messages":
            out.append(payload[0])
    return out


@pytest.mark.asyncio
async def test_nostream_model_still_reaches_the_messages_channel() -> None:
    """The node-end emitter has no nostream check, so the finished message lands."""
    chunks = await _messages_events(nostream=True)
    assert len(chunks) == 1, "expected exactly the node-end emission"


@pytest.mark.asyncio
async def test_that_message_carries_tool_calls_and_reasoning() -> None:
    """This is what `_emit_message_chunk` gets to read."""
    (chunk,) = await _messages_events(nostream=True)

    assert [tc["name"] for tc in chunk.tool_calls] == ["web_search"]

    blocks = chunk.content_blocks
    kinds = [b["type"] for b in blocks]
    assert "reasoning" in kinds, f"reasoning block was filtered out: {kinds}"
    reasoning = next(b for b in blocks if b["type"] == "reasoning")
    assert reasoning["reasoning"] == "Comedy, under 2h."


@pytest.mark.asyncio
async def test_the_tag_still_suppresses_token_streaming() -> None:
    """ADR-0001's invariant. Whole messages are fine; token deltas are not."""
    untagged = await _messages_events(nostream=False)
    tagged = await _messages_events(nostream=True)
    # FakeMessagesListChatModel does not stream, so both see one node-end event;
    # the guarantee under test is that the tag never ADDS emissions.
    assert len(tagged) <= len(untagged)


# ---------------------------------------------------------------------------
# Capture: what the dispatch keeps, and what it refuses to keep
#
# Read off the FINAL messages, not the stream. The stream's node-end emitter
# drops anything from a nested graph unless asked for `subgraphs=True`, and
# deepagents nests its agent loop — so a stream-based capture collected nothing
# while every flag looked correct.
# ---------------------------------------------------------------------------


def _thinking(text: str) -> AIMessage:
    """Anthropic's wire shape."""
    return AIMessage(
        content=[{"type": "thinking", "thinking": text, "signature": "s"}],
        response_metadata={"model_provider": "anthropic"},
    )


def test_collect_keeps_reasoning_blocks_in_order() -> None:
    from harness.subagent_dispatch import _reasoning_from_messages

    out, kinds = _reasoning_from_messages([_thinking("First."), _thinking("Second.")])
    assert out == ["First.", "Second."]
    assert "reasoning" in kinds


def test_collect_caps_at_the_budget_and_marks_the_cut() -> None:
    """`activity_log` is cumulative and re-sent on every values event, so an
    unbounded thought would be paid for on every stream update for the life of
    the thread."""
    from harness.subagent_dispatch import _REASONING_CAP_CHARS, _reasoning_from_messages

    out, _ = _reasoning_from_messages(
        [_thinking("x" * (_REASONING_CAP_CHARS * 2)), _thinking("later thought")]
    )
    assert len("".join(out)) <= _REASONING_CAP_CHARS + 1
    assert out[0].endswith("…")
    assert "later thought" not in "".join(out)


def test_collect_reports_the_kinds_it_saw() -> None:
    """This is what separates "the provider withheld the summary" from "we
    looked in the wrong place"."""
    from harness.subagent_dispatch import _reasoning_from_messages

    out, kinds = _reasoning_from_messages(
        [AIMessage(content=[{"type": "text", "text": "the answer"}])]
    )
    assert out == []
    assert kinds == {"text"}


def test_collect_ignores_blank_reasoning() -> None:
    from harness.subagent_dispatch import _reasoning_from_messages

    out, _ = _reasoning_from_messages([_thinking("   ")])
    assert out == []


def test_collect_survives_a_message_whose_blocks_will_not_parse() -> None:
    """`content_blocks` parses lazily; a malformed block must not fail the
    dispatch it was only narrating."""
    from harness.subagent_dispatch import _reasoning_from_messages

    class _Exploding:
        @property
        def content_blocks(self) -> Any:
            raise ValueError("unparseable content")

    out, _ = _reasoning_from_messages([_Exploding()])  # type: ignore[list-item]
    assert out == []


# ---------------------------------------------------------------------------
# Provider configuration
# ---------------------------------------------------------------------------


class _FakeAnthropic:
    """Stands in for ChatAnthropic: has `thinking` and `max_tokens` fields."""

    thinking: Any = None
    max_tokens: Any = None


class _FakeOpenAI:
    """Stands in for ChatOpenAI: has `reasoning` and `use_responses_api`."""

    reasoning: Any = None
    use_responses_api: Any = None


class _FakeOllama:
    """No reasoning fields at all — the unsupported case."""


def test_anthropic_gets_thinking_and_headroom_under_max_tokens() -> None:
    """The budget is spent INSIDE max_tokens, so a cap below it is an API
    error rather than a shorter answer."""
    from harness.subagent_factory import _apply_reasoning

    model = _FakeAnthropic()
    assert _apply_reasoning(model, "anthropic", "claude-sonnet-4-6", 4096) is True  # type: ignore[arg-type]
    assert model.thinking == {"type": "enabled", "budget_tokens": 4096}
    assert isinstance(model.max_tokens, int)
    assert model.max_tokens > 4096


def test_anthropic_budget_is_floored_at_the_provider_minimum() -> None:
    from harness.subagent_factory import _MIN_THINKING_BUDGET, _apply_reasoning

    model = _FakeAnthropic()
    _apply_reasoning(model, "anthropic", "claude-sonnet-4-6", 16)  # type: ignore[arg-type]
    assert model.thinking == {"type": "enabled", "budget_tokens": _MIN_THINKING_BUDGET}


def test_a_generous_max_tokens_is_left_alone() -> None:
    from harness.subagent_factory import _apply_reasoning

    model = _FakeAnthropic()
    model.max_tokens = 64000
    _apply_reasoning(model, "anthropic", "claude-sonnet-4-6", 2048)  # type: ignore[arg-type]
    assert model.max_tokens == 64000


def test_unsupported_provider_changes_nothing_and_says_so() -> None:
    """Returning False is what makes the caller log `reasoning_unsupported`
    instead of leaving the user wondering why nothing appeared."""
    from harness.subagent_factory import _apply_reasoning

    assert _apply_reasoning(_FakeOllama(), "ollama", "llama3", 4096) is False  # type: ignore[arg-type]
    # And a provider we do map, on a model object lacking the field, is also
    # honest rather than crashing the dispatch.
    assert _apply_reasoning(_FakeOllama(), "anthropic", "claude-sonnet-4-6", 4096) is False  # type: ignore[arg-type]


def test_openai_reasoning_forces_the_responses_transport() -> None:
    """Reasoning summaries exist ONLY on /v1/responses.

    The harness routes OpenAI to Chat Completions unless the model name forces
    otherwise, and Chat Completions never returns reasoning content — the model
    reasons internally and the tokens are simply not in the response. Setting
    `reasoning` without flipping the transport is the bug that made the feature
    log itself as enabled and then produce nothing, for ever.
    """
    from harness.subagent_factory import _apply_reasoning

    model = _FakeOpenAI()
    assert _apply_reasoning(model, "openai", "o3-mini", None) is True  # type: ignore[arg-type]
    assert model.use_responses_api is True
    assert model.reasoning == {"effort": "medium", "summary": "auto"}


def test_openai_model_that_does_not_reason_is_declined() -> None:
    """Sending `reasoning` to gpt-4o is an API error, so an agent left on a
    non-reasoning model must degrade to unsupported rather than breaking every
    dispatch it makes."""
    from harness.subagent_factory import _apply_reasoning

    model = _FakeOpenAI()
    assert _apply_reasoning(model, "openai", "gpt-4o", None) is False  # type: ignore[arg-type]
    assert model.reasoning is None
    assert model.use_responses_api is None


def test_openai_reasoning_families() -> None:
    from harness.subagent_factory import _openai_model_reasons

    for name in ("o1", "o3-mini", "o4-mini", "gpt-5", "gpt-5.6-luna", "GPT-5-MINI"):
        assert _openai_model_reasons(name) is True, name
    for name in ("gpt-4o", "gpt-4.1", "chatgpt-4o-latest", ""):
        assert _openai_model_reasons(name) is False, name


def test_openai_summaries_normalise_to_reasoning_blocks() -> None:
    """OpenAI and Anthropic put reasoning on the wire differently.

    Anthropic sends `{"type": "thinking", "thinking": "..."}`; OpenAI sends
    `{"type": "reasoning", "summary": [{"type": "summary_text", "text": ...}]}`
    — note `summary`, not a string, which is what `_message_text`'s docstring
    warns about. LangChain flattens both into `{"type": "reasoning",
    "reasoning": "..."}`, one block per summary entry, so `_collect_reasoning`
    reading `.get("reasoning")` is right for both. If a LangChain upgrade stops
    flattening, this fails instead of the panel going quietly empty on OpenAI.
    """
    from harness.subagent_dispatch import _reasoning_from_messages

    msg = AIMessage(
        content=[
            {
                "type": "reasoning",
                "id": "rs_1",
                "summary": [
                    {"type": "summary_text", "text": "Checking this week's AI news."},
                    {"type": "summary_text", "text": "Then grouping by topic."},
                ],
            },
            {"type": "text", "text": "Here is the news."},
        ],
        response_metadata={"model_provider": "openai"},
    )

    out, kinds = _reasoning_from_messages([msg])
    assert out == ["Checking this week's AI news.", "Then grouping by topic."]
    assert kinds == {"reasoning", "text"}


# ---------------------------------------------------------------------------
# Live emission
# ---------------------------------------------------------------------------


def test_live_events_are_cumulative_not_deltas() -> None:
    """Cumulative makes the live event idempotent and interchangeable with the
    durable activity_log entry — the reducer replaces on both, so a replayed
    event cannot double a thought up."""
    from harness.subagent_dispatch import _emit_reasoning_chunk
    from harness.subagent_factory import SubagentBuild

    sent: list[dict[str, Any]] = []
    build = SubagentBuild(
        id="a1", owner_id="me", name="agent", description="", graph=None, version=1
    )
    acc: list[str] = []
    seen: set[str] = set()

    for i, text in enumerate(("First.", "Second."), start=1):
        msg = AIMessage(
            id=f"ai-{i}",
            content=[{"type": "thinking", "thinking": text, "signature": "s"}],
            response_metadata={"model_provider": "anthropic"},
        )
        _emit_reasoning_chunk(sent.append, (msg, {}), build, "c1", acc, seen)

    assert [e["blocks"] for e in sent] == [["First."], ["First.", "Second."]]


def test_live_events_dedupe_on_message_id() -> None:
    """The same message can legitimately reach the stream more than once."""
    from harness.subagent_dispatch import _emit_reasoning_chunk
    from harness.subagent_factory import SubagentBuild

    sent: list[dict[str, Any]] = []
    build = SubagentBuild(
        id="a1", owner_id="me", name="agent", description="", graph=None, version=1
    )
    msg = AIMessage(
        id="ai-1",
        content=[{"type": "thinking", "thinking": "Once.", "signature": "s"}],
        response_metadata={"model_provider": "anthropic"},
    )
    acc: list[str] = []
    seen: set[str] = set()
    _emit_reasoning_chunk(sent.append, (msg, {}), build, "c1", acc, seen)
    _emit_reasoning_chunk(sent.append, (msg, {}), build, "c1", acc, seen)

    assert len(sent) == 1
    assert acc == ["Once."]


def test_live_emission_is_silent_when_there_is_no_reasoning() -> None:
    """A text-only turn must not push an empty event on every model call."""
    from harness.subagent_dispatch import _emit_reasoning_chunk
    from harness.subagent_factory import SubagentBuild

    sent: list[dict[str, Any]] = []
    build = SubagentBuild(
        id="a1", owner_id="me", name="agent", description="", graph=None, version=1
    )
    _emit_reasoning_chunk(
        sent.append,
        (AIMessage(id="ai-1", content=[{"type": "text", "text": "answer"}]), {}),
        build,
        "c1",
        [],
        set(),
    )
    assert sent == []


# ---------------------------------------------------------------------------
# Live narration off the `values` channel
#
# The `messages` channel yields nothing from the nested stream in production
# (measured: writer present, `messages=0`), and four spikes failed to reproduce
# it. `values` demonstrably arrives — the final answer is built from it — so
# the live path reads that instead. `values` is the whole state each superstep,
# so every emitter here is a full re-scan and must be idempotent.
# ---------------------------------------------------------------------------


def _build() -> Any:
    from harness.subagent_factory import SubagentBuild

    return SubagentBuild(
        id="a1", owner_id="me", name="agent", description="", graph=None, version=1
    )


def test_tool_calls_are_announced_once_across_supersteps() -> None:
    from harness.subagent_dispatch import _emit_tool_calls_from_state

    sent: list[dict[str, Any]] = []
    seen: set[str] = set()
    first = AIMessage(id="ai-1", content="", tool_calls=[
        {"name": "web_search", "args": {"q": "a"}, "id": "tc-1"},
    ])
    second = AIMessage(id="ai-2", content="", tool_calls=[
        {"name": "web_search", "args": {"q": "b"}, "id": "tc-2"},
    ])

    # Superstep 1 carries one call; superstep 2 carries BOTH, because `values`
    # is cumulative state. The second scan must announce only the new one.
    _emit_tool_calls_from_state(sent.append, {"messages": [first]}, _build(), "c1", seen)
    _emit_tool_calls_from_state(
        sent.append, {"messages": [first, second]}, _build(), "c1", seen
    )

    assert [e["tool_call_id"] for e in sent] == ["tc-1", "tc-2"]


def test_reasoning_is_silent_when_a_superstep_adds_nothing() -> None:
    """A long tool loop re-delivers the same state repeatedly; pushing an
    identical event each time would be pure noise on the wire."""
    from harness.subagent_dispatch import _emit_reasoning_from_state

    sent: list[dict[str, Any]] = []
    acc: list[str] = []
    seen: set[str] = set()
    msg = AIMessage(
        id="ai-1",
        content=[{"type": "thinking", "thinking": "Only thought.", "signature": "s"}],
        response_metadata={"model_provider": "anthropic"},
    )
    state = {"messages": [msg]}

    _emit_reasoning_from_state(sent.append, state, _build(), "c1", acc, seen)
    _emit_reasoning_from_state(sent.append, state, _build(), "c1", acc, seen)
    _emit_reasoning_from_state(sent.append, state, _build(), "c1", acc, seen)

    assert len(sent) == 1
    assert acc == ["Only thought."]


def test_reasoning_grows_cumulatively_as_supersteps_add_thoughts() -> None:
    from harness.subagent_dispatch import _emit_reasoning_from_state

    sent: list[dict[str, Any]] = []
    acc: list[str] = []
    seen: set[str] = set()

    def think(i: int, text: str) -> AIMessage:
        return AIMessage(
            id=f"ai-{i}",
            content=[{"type": "thinking", "thinking": text, "signature": "s"}],
            response_metadata={"model_provider": "anthropic"},
        )

    one, two = think(1, "First."), think(2, "Second.")
    _emit_reasoning_from_state(sent.append, {"messages": [one]}, _build(), "c1", acc, seen)
    _emit_reasoning_from_state(
        sent.append, {"messages": [one, two]}, _build(), "c1", acc, seen
    )

    assert [e["blocks"] for e in sent] == [["First."], ["First.", "Second."]]


def test_state_scan_tolerates_a_missing_or_odd_messages_key() -> None:
    from harness.subagent_dispatch import (
        _emit_reasoning_from_state,
        _emit_tool_calls_from_state,
    )

    for state in ({}, {"messages": None}, {"messages": "not a list"}):
        assert _emit_tool_calls_from_state(
            lambda _e: None, state, _build(), "c1", set()  # type: ignore[arg-type]
        ) == 0
        assert _emit_reasoning_from_state(
            lambda _e: None, state, _build(), "c1", [], set()  # type: ignore[arg-type]
        ) == 0
