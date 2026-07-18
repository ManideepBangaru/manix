"""Integration tests for the HITL interrupt bridge (ADR-0012).

These drive a real ``StateGraph`` (with a checkpointer) through
``invoke_subagent`` to the point a subagent ``interrupt()`` fires, and then
**resume** it — the end-to-end path that ``ask_user`` / tool-approval always
lacked. The bug that motivated ADR-0012 survived precisely because no test
exercised the resume leg through the real dispatch (the Test panel catches the
interrupt and never resumes).

The subagent here is a minimal two-line graph that interrupts once with an
``ask_user``-shaped payload and then answers using the resume value — enough to
prove the bridge pauses the supervisor thread and threads ``Command(resume=...)``
back into the paused subagent. No LLM, no DB.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, TypedDict

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_config
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, interrupt

from harness import subagent_dispatch
from harness.subagent_dispatch import invoke_subagent
from harness.subagent_factory import SubagentBuild


@pytest.fixture(autouse=True)
def _stub_version_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip the lock-config-per-thread snapshot.

    It reaches into ``langgraph_runtime``'s thread store (app-runtime
    machinery), which isn't wired in a unit test. The bridge under test is
    independent of it.
    """

    async def _noop(thread_id: str, agent_id: str, current_version: int) -> int:
        return current_version

    monkeypatch.setattr(subagent_dispatch, "_ensure_version_snapshot", _noop)

_ASK_PAYLOAD: dict[str, Any] = {
    "type": "ask_user",
    "request_id": "req-test",
    "agent": "movie-recommender",
    "agent_id": "agent-1",
    "questions": [
        {"question": "Genre?", "options": [{"id": "action", "label": "Action"}]}
    ],
    "rationale": "need a genre",
}


class _SubState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


def _make_asking_subagent() -> Any:
    """A subagent that interrupts once, then answers with the resume value.

    Compiled WITHOUT a checkpointer so it inherits the parent's at runtime —
    the same contract real subagents use (``subagent_factory._compile``).
    """

    async def ask_node(state: _SubState) -> dict[str, Any]:
        answer = interrupt(_ASK_PAYLOAD)
        return {"messages": [AIMessage(content=f"picked:{answer}")]}

    g: StateGraph = StateGraph(_SubState)
    g.add_node("ask", ask_node)
    g.add_edge(START, "ask")
    g.add_edge("ask", END)
    return g.compile()


def _build(graph: Any) -> SubagentBuild:
    return SubagentBuild(
        id="agent-1",
        owner_id="me",
        name="movie-recommender",
        description="",
        graph=graph,
        version=1,
    )


class _ParentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    result: dict[str, Any]


def _make_parent(build: SubagentBuild, *, stage_size: int) -> Any:
    """A one-node supervisor stand-in that dispatches via ``invoke_subagent``."""

    async def run_node(state: _ParentState) -> dict[str, Any]:
        parent_cfg = get_config()
        result = await invoke_subagent(
            build=build,
            task="movies for tonight",
            parent_cfg=parent_cfg,
            call_id="call-1",
            stage_size=stage_size,
        )
        return {"result": result, "messages": [AIMessage(content=result["content"])]}

    g: StateGraph = StateGraph(_ParentState)
    g.add_node("run", run_node)
    g.add_edge(START, "run")
    g.add_edge("run", END)
    return g.compile(checkpointer=InMemorySaver())


async def test_ask_user_interrupt_pauses_supervisor_then_resumes() -> None:
    """Single-subagent stage: the ask surfaces to the parent thread, then resumes."""
    parent = _make_parent(_build(_make_asking_subagent()), stage_size=1)
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}

    # First run: the subagent interrupts, and the bridge re-surfaces the SAME
    # ask_user payload as a supervisor-level __interrupt__ (what the frontend
    # renders). The turn is paused — no result yet.
    paused = await parent.ainvoke({"messages": [HumanMessage(content="hi")]}, config=cfg)
    assert "__interrupt__" in paused
    interrupts = paused["__interrupt__"]
    assert len(interrupts) == 1
    assert interrupts[0].value["type"] == "ask_user"
    assert interrupts[0].value["questions"][0]["question"] == "Genre?"

    # Resume with the user's decision → routed into the paused subagent, which
    # answers using it. No dangling interrupt remains.
    decision = {"answers": [{"selected": ["action"]}]}
    done = await parent.ainvoke(Command(resume=decision), config=cfg)
    assert "__interrupt__" not in done
    assert done["result"]["content"] == f"picked:{decision}"
    assert done["result"]["agent_name"] == "movie-recommender"


async def test_no_interrupt_path_is_unchanged() -> None:
    """A subagent that never interrupts returns its answer in one pass."""

    async def plain_node(state: _SubState) -> dict[str, Any]:
        return {"messages": [AIMessage(content="here are 3 movies")]}

    g: StateGraph = StateGraph(_SubState)
    g.add_node("answer", plain_node)
    g.add_edge(START, "answer")
    g.add_edge("answer", END)

    parent = _make_parent(_build(g.compile()), stage_size=1)
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}
    done = await parent.ainvoke({"messages": [HumanMessage(content="hi")]}, config=cfg)
    assert "__interrupt__" not in done
    assert done["result"]["content"] == "here are 3 movies"


async def test_parallel_stage_skips_hitl_with_a_note() -> None:
    """Parallel stage (stage_size>1): the ask is never surfaced; the subagent
    stops with a graceful note instead of pausing, dangling, or looping."""
    from harness.subagent_dispatch import _PARALLEL_HITL_NOTE

    parent = _make_parent(_build(_make_asking_subagent()), stage_size=2)
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}

    done = await parent.ainvoke({"messages": [HumanMessage(content="hi")]}, config=cfg)
    # No pause — the stage keeps moving, and no infinite loop.
    assert "__interrupt__" not in done
    assert done["result"]["content"] == _PARALLEL_HITL_NOTE
