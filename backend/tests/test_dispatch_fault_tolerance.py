"""One failing specialist must not discard the others' work.

LangGraph cancels every in-flight sibling when a `Send` task raises anything
that is not `GraphBubbleUp` (`pregel/_runner.py`). So before `_run_guarded`, a
single provider hiccup in one specialist threw away the completed answers of
every other specialist in the same parallel stage and failed the whole turn.

These drive the real `_run_guarded` through a real fan-out graph — no DB, no
provider key, no LLM.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any, TypedDict

import pytest
from langchain_core.messages import AIMessage, BaseMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, Send, interrupt

from harness import subagent_dispatch, supervisor
from harness.subagent_factory import SubagentBuild


@pytest.fixture(autouse=True)
def _stub_version_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _noop(thread_id: str, agent_id: str, current_version: int) -> int:
        return current_version

    monkeypatch.setattr(subagent_dispatch, "_ensure_version_snapshot", _noop)


class _SubState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


def _raising_subagent(exc: Exception) -> Any:
    async def node(state: _SubState) -> dict[str, Any]:
        raise exc

    g: StateGraph = StateGraph(_SubState)
    g.add_node("boom", node)
    g.add_edge(START, "boom")
    g.add_edge("boom", END)
    return g.compile()


def _slow_subagent(delay: float, answer: str) -> Any:
    async def node(state: _SubState) -> dict[str, Any]:
        await asyncio.sleep(delay)
        return {"messages": [AIMessage(content=answer)]}

    g: StateGraph = StateGraph(_SubState)
    g.add_node("work", node)
    g.add_edge(START, "work")
    g.add_edge("work", END)
    return g.compile()


def _asking_subagent() -> Any:
    async def node(state: _SubState) -> dict[str, Any]:
        answer = interrupt({"type": "ask_user", "questions": []})
        return {"messages": [AIMessage(content=f"picked:{answer}")]}

    g: StateGraph = StateGraph(_SubState)
    g.add_node("ask", node)
    g.add_edge(START, "ask")
    g.add_edge("ask", END)
    return g.compile()


def _build(name: str, graph: Any, agent_id: str = "a1") -> SubagentBuild:
    return SubagentBuild(
        id=agent_id,
        owner_id="me",
        name=name,
        description="",
        graph=graph,
        version=1,
    )


class _FanState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    results: Annotated[list[dict[str, Any]], lambda a, b: [*(a or []), *b]]


def _fanout_parent(builds: list[SubagentBuild]) -> Any:
    """A parent that Sends one guarded dispatch per build, like stage_runner."""

    # Keyed by name and looked up from this closure — exactly how the real
    # supervisor does it. Send payloads are checkpointed, so putting a
    # SubagentBuild (which holds a compiled graph) in one is not serializable.
    registry = {b.name: b for b in builds}

    async def run_one(payload: dict[str, Any]) -> dict[str, Any]:
        from langgraph.config import get_config

        build = registry[payload["agent_name"]]
        result = await supervisor._run_guarded(
            build, f"do {build.name}", get_config() or {}, payload["call_id"]
        )
        return {"results": [result]}

    def fan(state: _FanState) -> list[Send]:
        return [
            Send("run_one", {"agent_name": b.name, "call_id": f"call-{i}"})
            for i, b in enumerate(builds)
        ]

    g: StateGraph = StateGraph(_FanState)
    g.add_node("start", lambda s: {})
    g.add_node("run_one", run_one)
    g.add_edge(START, "start")
    g.add_conditional_edges("start", fan, ["run_one"])
    g.add_edge("run_one", END)
    return g.compile(checkpointer=InMemorySaver())


async def test_a_failing_specialist_does_not_discard_its_siblings() -> None:
    parent = _fanout_parent(
        [
            _build("news", _slow_subagent(0.05, "news done"), "a1"),
            _build("movies", _raising_subagent(RuntimeError("provider 503")), "a2"),
        ]
    )

    out = await parent.ainvoke(
        {"messages": [], "results": []},
        config={"configurable": {"thread_id": "t-isolation"}},
    )

    assert len(out["results"]) == 2
    by_name = {r["agent_name"]: r for r in out["results"]}
    assert by_name["news"]["content"] == "news done"
    assert "error" not in by_name["news"]

    failed = by_name["movies"]
    assert "could not complete" in failed["content"]
    assert failed["error"].startswith("RuntimeError")
    # The technical string must never reach the chat bubble.
    assert "provider 503" not in failed["content"]


async def test_the_guard_does_not_swallow_an_interrupt() -> None:
    """GraphBubbleUp must pass through — it is the entire HITL bridge."""
    parent = _fanout_parent([_build("asker", _asking_subagent(), "a1")])
    cfg = {"configurable": {"thread_id": "t-interrupt"}}

    paused = await parent.ainvoke({"messages": [], "results": []}, config=cfg)
    assert "__interrupt__" in paused

    done = await parent.ainvoke(Command(resume="action"), config=cfg)
    assert done["results"][0]["content"] == "picked:action"
    assert "error" not in done["results"][0]


async def test_timeout_becomes_a_failure_result_not_a_raise(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(supervisor, "_SUBAGENT_TIMEOUT_S", 0.05)
    parent = _fanout_parent([_build("slow", _slow_subagent(1.0, "never"), "a1")])

    out = await parent.ainvoke(
        {"messages": [], "results": []},
        config={"configurable": {"thread_id": "t-timeout"}},
    )

    result = out["results"][0]
    assert "timed out" in result["error"]
    assert "could not complete" in result["content"]
    # Specifically NOT the task text echoed back as an answer.
    assert "do slow" not in result["content"]


async def test_cancelled_error_is_not_swallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BaseException must pass through — cancellation is not a tool failure.

    Stubbed at `invoke_subagent` rather than raised from inside a graph node:
    real cancellation arrives from *outside* (the task is cancelled), and
    LangGraph's runner has its own handling for a node that raises it, which
    would test that machinery instead of these except clauses.
    """

    async def _cancel(**_kw: Any) -> dict[str, Any]:
        raise asyncio.CancelledError()

    monkeypatch.setattr(supervisor, "invoke_subagent", _cancel)
    build = _build("cancelled", _slow_subagent(0.0, "unused"), "a1")

    with pytest.raises(asyncio.CancelledError):
        await supervisor._run_guarded(build, "task", {"configurable": {}}, "c1")


def test_failure_note_never_leaks_the_technical_error() -> None:
    r = supervisor._failure_result(
        "movie-agent",
        "a1",
        "c1",
        reason="error",
        error="APIStatusError: {'key': 'sk-secret-in-response-body'}",
    )
    assert "sk-secret" not in r["content"]
    assert "sk-secret" in r["error"]


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (ConnectionError("refused"), True),
        (ValueError("bad schema"), False),
        (TimeoutError("slow"), False),
        (GraphInterrupt(()), False),
    ],
)
def test_retry_predicate(exc: Exception, expected: bool) -> None:
    assert supervisor._is_transient_provider_error(exc) is expected


@pytest.mark.parametrize(
    ("status", "expected"),
    [(429, True), (500, True), (503, True), (400, False), (401, False), (404, False)],
)
def test_retry_predicate_by_status_code(status: int, expected: bool) -> None:
    import httpx

    exc = httpx.HTTPStatusError(
        "boom",
        request=httpx.Request("GET", "https://api.example"),
        response=httpx.Response(status),
    )
    assert supervisor._is_transient_provider_error(exc) is expected
