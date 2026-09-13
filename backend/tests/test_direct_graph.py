"""Direct-to-agent mode: one specialist, no supervisor.

The supervisor is fully bypassed here, so everything it used to provide has to
be re-provided or deliberately dropped — the Activity Panel's opening event,
post-turn memory extraction, and a call_id that survives a HITL pause.
"""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, interrupt

from harness import direct, subagent_dispatch
from harness.subagent_factory import SubagentBuild


@pytest.fixture(autouse=True)
def _stub_version_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _noop(thread_id: str, agent_id: str, current_version: int) -> int:
        return current_version

    monkeypatch.setattr(subagent_dispatch, "_ensure_version_snapshot", _noop)


@pytest.fixture(autouse=True)
def _no_extraction(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Capture extraction calls instead of firing a real MCP round-trip."""
    calls: list[dict[str, Any]] = []

    def _spy(**kw: Any) -> None:
        calls.append(kw)

    monkeypatch.setattr(direct, "_schedule_post_turn_extract", _spy)
    return calls


class _SubState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


def _answering(answer: str) -> Any:
    async def node(state: _SubState) -> dict[str, Any]:
        return {"messages": [AIMessage(content=answer)]}

    g: StateGraph = StateGraph(_SubState)
    g.add_node("a", node)
    g.add_edge(START, "a")
    g.add_edge("a", END)
    return g.compile()


def _asking() -> Any:
    async def node(state: _SubState) -> dict[str, Any]:
        picked = interrupt({"type": "ask_user", "questions": []})
        return {"messages": [AIMessage(content=f"picked:{picked}")]}

    g: StateGraph = StateGraph(_SubState)
    g.add_node("ask", node)
    g.add_edge(START, "ask")
    g.add_edge("ask", END)
    return g.compile()


def _install(monkeypatch: pytest.MonkeyPatch, graph: Any, name: str = "movie-agent") -> None:
    async def _build(agent_id: Any) -> SubagentBuild:
        return SubagentBuild(
            id=str(agent_id),
            owner_id="me",
            name=name,
            description="",
            graph=graph,
            version=1,
        )

    monkeypatch.setattr(direct, "build_subagent", _build)


def _cfg(thread: str, agent_id: str | None = "agent-1") -> dict[str, Any]:
    configurable: dict[str, Any] = {"thread_id": thread}
    if agent_id is not None:
        configurable["agent_id"] = agent_id
    return {"configurable": configurable}


async def test_answers_verbatim_from_the_named_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, _answering("here are 3 films"))
    graph = direct.build_direct_graph(checkpointer=InMemorySaver())

    out = await graph.ainvoke(
        {"messages": [HumanMessage(content="recommend something")]},
        config=_cfg("t-direct"),
    )

    final = out["messages"][-1]
    assert final.content == "here are 3 films"
    assert final.additional_kwargs["source"] == "direct_agent"
    assert final.additional_kwargs["source_agent"] == "movie-agent"


async def test_opens_a_panel_turn_the_frontend_can_render(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The reducer opens a turn ONLY on `router_decided`, so a direct turn has
    to emit one or the Activity Panel renders nothing at all."""
    _install(monkeypatch, _answering("ok"))
    graph = direct.build_direct_graph(checkpointer=InMemorySaver())

    out = await graph.ainvoke(
        {"messages": [HumanMessage(content="hi")]}, config=_cfg("t-panel")
    )

    kinds = [e["kind"] for e in out["activity_log"]]
    assert kinds == [
        "router_decided",
        "subagent_started",
        "subagent_finished",
        "final_emitted",
    ]
    assert out["activity_log"][0]["mode"] == "direct"
    assert out["activity_log"][-1]["mode"] == "direct"


async def test_pauses_and_resumes_on_the_same_call_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The call_id IS the subagent's checkpoint namespace.

    `begin` seals it into state precisely so a resume — which re-runs dispatch
    from the top — reuses it instead of minting a new one and orphaning the
    paused subagent.
    """
    _install(monkeypatch, _asking())
    graph = direct.build_direct_graph(checkpointer=InMemorySaver())
    cfg = _cfg("t-pause")

    paused = await graph.ainvoke(
        {"messages": [HumanMessage(content="ask me")]}, config=cfg
    )
    assert "__interrupt__" in paused
    sealed = paused["call_id"]
    assert sealed

    done = await graph.ainvoke(Command(resume="action"), config=cfg)
    assert done["call_id"] == sealed, "resume must not mint a new call_id"
    assert done["messages"][-1].content == "picked:action"


async def test_schedules_memory_extraction(
    monkeypatch: pytest.MonkeyPatch, _no_extraction: list[dict[str, Any]]
) -> None:
    """Extraction lives in chitchat_node and emit_final_node, neither of which
    runs here — so without an explicit call a direct thread stops learning."""
    _install(monkeypatch, _answering("ok"))
    graph = direct.build_direct_graph(checkpointer=InMemorySaver())

    await graph.ainvoke(
        {"messages": [HumanMessage(content="remember I like sci-fi")]},
        config=_cfg("t-extract"),
    )

    assert len(_no_extraction) == 1
    assert _no_extraction[0]["thread_id"] == "t-extract"


async def test_a_deleted_agent_fails_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _boom(agent_id: Any) -> SubagentBuild:
        raise LookupError(f"agent_config {agent_id} not found")

    monkeypatch.setattr(direct, "build_subagent", _boom)
    graph = direct.build_direct_graph(checkpointer=InMemorySaver())

    out = await graph.ainvoke(
        {"messages": [HumanMessage(content="hi")]}, config=_cfg("t-gone")
    )

    assert "could not complete" in out["messages"][-1].content
    finished = [e for e in out["activity_log"] if e["kind"] == "subagent_finished"][0]
    assert finished["error"].startswith("LookupError")


async def test_missing_agent_id_is_a_clean_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, _answering("never"))
    graph = direct.build_direct_graph(checkpointer=InMemorySaver())

    out = await graph.ainvoke(
        {"messages": [HumanMessage(content="hi")]},
        config=_cfg("t-noagent", agent_id=None),
    )

    assert "could not complete" in out["messages"][-1].content


def test_latest_user_text_handles_block_content() -> None:
    """Anthropic-style content blocks, and the newest human turn wins."""
    assert direct._latest_user_text([HumanMessage(content="first"), AIMessage(content="a"), HumanMessage(content="second")]) == "second"
    assert direct._latest_user_text(
        [HumanMessage(content=[{"type": "text", "text": "one "}, {"type": "text", "text": "two"}])]
    ) == "one two"
    assert direct._latest_user_text([]) == ""
