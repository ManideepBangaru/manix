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
