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

import asyncio
import operator
import uuid
from typing import Annotated, Any, TypedDict

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_config
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, Send, interrupt

from harness import subagent_dispatch
from harness.subagent_dispatch import invoke_subagent
from harness.subagent_factory import SubagentBuild
from harness.tools.ask_user import build_ask_user_tool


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


def _make_asking_subagent(payload: dict[str, Any] | None = None) -> Any:
    """A subagent that interrupts once, then answers with the resume value.

    Compiled WITHOUT a checkpointer so it inherits the parent's at runtime —
    the same contract real subagents use (``subagent_factory._compile``).

    ``payload`` defaults to the shared ``_ASK_PAYLOAD``; pass a distinct one per
    agent when the test cares about which specialist is asking (the real
    ``ask_user`` tool stamps ``agent`` from its own contextvar, so each
    concurrent ask carries its own).
    """
    ask_payload = payload if payload is not None else _ASK_PAYLOAD

    async def ask_node(state: _SubState) -> dict[str, Any]:
        answer = interrupt(ask_payload)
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


def _make_parent(build: SubagentBuild) -> Any:
    """A one-node supervisor stand-in that dispatches via ``invoke_subagent``."""

    async def run_node(state: _ParentState) -> dict[str, Any]:
        parent_cfg = get_config()
        result = await invoke_subagent(
            build=build,
            task="movies for tonight",
            parent_cfg=parent_cfg,
            call_id="call-1",
        )
        return {"result": result, "messages": [AIMessage(content=result["content"])]}

    g: StateGraph = StateGraph(_ParentState)
    g.add_node("run", run_node)
    g.add_edge(START, "run")
    g.add_edge("run", END)
    return g.compile(checkpointer=InMemorySaver())


async def test_ask_user_interrupt_pauses_supervisor_then_resumes() -> None:
    """Single-subagent stage: the ask surfaces to the parent thread, then resumes."""
    parent = _make_parent(_build(_make_asking_subagent()))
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

    parent = _make_parent(_build(g.compile()))
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}
    done = await parent.ainvoke({"messages": [HumanMessage(content="hi")]}, config=cfg)
    assert "__interrupt__" not in done
    assert done["result"]["content"] == "here are 3 movies"


# ---------------------------------------------------------------------------
# Parallel-stage HITL (ADR-0013)
#
# These drive a real ``Send`` fan-out — the supervisor's actual shape — rather
# than a single node, because the property under test is precisely that each
# ``run_subagent`` task interrupts independently. Until v1.10 an interrupt in a
# stage of >1 was replaced with a canned "asking isn't supported here" note,
# which is what silently dropped half of a two-part request in production.
# ---------------------------------------------------------------------------


class _FanState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    results: Annotated[list[dict[str, Any]], operator.add]


def _make_slow_subagent(answer: str, delay: float) -> Any:
    """A subagent that never asks and takes ``delay`` seconds to answer."""

    async def work_node(state: _SubState) -> dict[str, Any]:
        await asyncio.sleep(delay)
        return {"messages": [AIMessage(content=answer)]}

    g: StateGraph = StateGraph(_SubState)
    g.add_node("work", work_node)
    g.add_edge(START, "work")
    g.add_edge("work", END)
    return g.compile()


def _named_build(graph: Any, name: str, agent_id: str) -> SubagentBuild:
    return SubagentBuild(
        id=agent_id, owner_id="me", name=name, description="", graph=graph, version=1
    )


def _make_fanout_parent(specs: list[tuple[SubagentBuild, str]]) -> Any:
    """Supervisor stand-in that fans out one stage via ``Send``, as v1.5+ does."""

    async def run_node(payload: dict[str, Any]) -> dict[str, Any]:
        build, call_id = specs[payload["_idx"]]
        result = await invoke_subagent(
            build=build,
            task="t",
            parent_cfg=get_config(),
            call_id=call_id,
        )
        return {"results": [result]}

    def fan_out(_state: _FanState) -> list[Send]:
        return [Send("run", {"_idx": i}) for i in range(len(specs))]

    g: StateGraph = StateGraph(_FanState)
    g.add_node("run", run_node)
    g.add_conditional_edges(START, fan_out, ["run"])
    g.add_edge("run", END)
    return g.compile(checkpointer=InMemorySaver())


async def test_one_agent_asks_while_its_sibling_keeps_working() -> None:
    """The headline guarantee: asking does not cancel or stall the other agent.

    The slow sibling must have finished *at the pause* — not on the resume leg —
    otherwise "ask while the other works in the background" isn't true.
    """
    asker = _named_build(_make_asking_subagent(), "movie-recommender", "agent-1")
    worker = _named_build(_make_slow_subagent("news done", 0.3), "news-fetcher", "agent-2")
    parent = _make_fanout_parent([(asker, "call-a"), (worker, "call-b")])
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}

    paused = await parent.ainvoke({"messages": [HumanMessage(content="hi")]}, config=cfg)

    assert "__interrupt__" in paused
    assert len(paused["__interrupt__"]) == 1
    asked = paused["__interrupt__"][0].value
    assert asked["type"] == "ask_user"
    # Payload is stamped so the card can name the asking specialist.
    assert asked["agent"] == "movie-recommender"
    assert asked["call_id"] == "call-a"

    # The sibling completed during the same superstep.
    contents = [r["content"] for r in paused.get("results", [])]
    assert "news done" in contents, f"sibling should have finished; got {contents}"

    done = await parent.ainvoke(Command(resume="action"), config=cfg)
    assert "__interrupt__" not in done
    # Exactly one entry each: the completed sibling must NOT re-run and append a
    # second result on resume. `stage_results` feeds emit_final, so a duplicate
    # would render the same agent's answer twice in the final message.
    assert len(done["results"]) == 2, done["results"]
    assert sorted(r["content"] for r in done["results"]) == [
        "news done",
        "picked:action",
    ]


async def test_two_agents_asking_queue_and_drain_one_at_a_time() -> None:
    """Two simultaneous asks surface together and drain by ``Interrupt.id``.

    LangGraph's own pending-interrupt list *is* the queue — resuming one id
    leaves the other cleanly pending, which is what lets the UI show one card
    at a time without tracking state across resumes.
    """
    a = _named_build(_make_asking_subagent(), "movie-recommender", "agent-1")
    b = _named_build(_make_asking_subagent(), "restaurant-picker", "agent-2")
    parent = _make_fanout_parent([(a, "call-a"), (b, "call-b")])
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}

    paused = await parent.ainvoke({"messages": [HumanMessage(content="hi")]}, config=cfg)
    pending = list(paused["__interrupt__"])
    assert len(pending) == 2
    assert {i.value["call_id"] for i in pending} == {"call-a", "call-b"}
    assert all(i.id for i in pending), "each interrupt needs an id to key the answer"

    # Drain the first only — the second must remain pending.
    still = await parent.ainvoke(Command(resume={pending[0].id: "first"}), config=cfg)
    remaining = list(still.get("__interrupt__") or ())
    assert len(remaining) == 1
    assert remaining[0].value["call_id"] != pending[0].value["call_id"]

    done = await parent.ainvoke(
        Command(resume={remaining[0].id: "second"}), config=cfg
    )
    assert "__interrupt__" not in done
    assert {r["content"] for r in done["results"]} == {"picked:first", "picked:second"}


async def test_parallel_asks_keep_their_own_identity() -> None:
    """Two concurrent asks must not be attributed to the same specialist.

    Both subagents here interrupt with the SAME shared payload — which hardcodes
    ``agent: movie-recommender`` / ``agent_id: agent-1``. That is the adversarial
    case: if ``_tag_payload`` trusted the payload, both cards would claim to come
    from the movie agent and the user would answer the wrong question. Dispatch
    identity must win.
    """
    a = _named_build(_make_asking_subagent(), "movie-recommender", "agent-1")
    b = _named_build(_make_asking_subagent(), "restaurant-picker", "agent-2")
    parent = _make_fanout_parent([(a, "call-a"), (b, "call-b")])
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}

    paused = await parent.ainvoke({"messages": [HumanMessage(content="hi")]}, config=cfg)
    by_call = {i.value["call_id"]: i.value for i in paused["__interrupt__"]}
    assert set(by_call) == {"call-a", "call-b"}
    assert by_call["call-a"]["agent"] == "movie-recommender"
    assert by_call["call-b"]["agent"] == "restaurant-picker"
    assert by_call["call-a"]["agent_id"] == "agent-1"
    assert by_call["call-b"]["agent_id"] == "agent-2"


# ---------------------------------------------------------------------------
# Two-level HITL: a sub-agent (deepagents helper) asks, not the agent itself.
#
# P9.2 gives the auto-added `general-purpose` helper the ask_user strategy
# block, which makes this path *likely* rather than merely possible — so it
# needs to be proven. deepagents' `task` tool invokes the helper graph from
# inside a tool call on the agent, so an ask from there is an interrupt two
# subgraph levels below the supervisor. The bridge reads the agent's persisted
# state at `checkpoint_ns = sub:<name>:<call_id>` to tell fresh-from-resume;
# nothing about that is level-aware, and this is what confirms it doesn't have
# to be.
# ---------------------------------------------------------------------------


def _make_delegating_subagent() -> Any:
    """An agent whose helper — not itself — calls the real ``ask_user`` tool.

    The delegate node mirrors what deepagents' `task` tool does: invoke the
    child graph directly, passing no config, so the run context (and with it
    ``ask_user``'s contextvars) is inherited.
    """
    tool = build_ask_user_tool()

    async def helper_node(state: _SubState) -> dict[str, Any]:
        rendered = await tool.ainvoke(
            {
                "questions": [
                    {
                        "question": "Genre?",
                        "options": [
                            {"id": "action", "label": "Action"},
                            {"id": "scifi", "label": "Sci-Fi"},
                        ],
                        "allow_other": True,
                        "multi_select": False,
                    }
                ],
                "rationale": "the helper needs it",
            }
        )
        return {"messages": [AIMessage(content=f"helper got: {rendered}")]}

    helper: StateGraph = StateGraph(_SubState)
    helper.add_node("ask", helper_node)
    helper.add_edge(START, "ask")
    helper.add_edge("ask", END)
    child = helper.compile()

    async def delegate_node(state: _SubState) -> dict[str, Any]:
        out = await child.ainvoke({"messages": [HumanMessage(content="sub-task")]})
        return {"messages": [AIMessage(content=out["messages"][-1].content)]}

    g: StateGraph = StateGraph(_SubState)
    g.add_node("delegate", delegate_node)
    g.add_edge(START, "delegate")
    g.add_edge("delegate", END)
    return g.compile()


async def test_sub_subagent_ask_user_pauses_and_resumes() -> None:
    parent = _make_parent(_build(_make_delegating_subagent()))
    cfg = {"configurable": {"thread_id": str(uuid.uuid4())}}

    paused = await parent.ainvoke(
        {"messages": [HumanMessage(content="hi")]}, config=cfg
    )
    assert "__interrupt__" in paused
    payload = paused["__interrupt__"][0].value
    assert payload["type"] == "ask_user"
    # Attribution is the *agent*, not the helper: `ask_user` stamps the payload
    # from contextvars bound once per dispatch. That is the right answer for
    # the card — the user knows "movie-recommender", not its internal helpers.
    assert payload["agent"] == "movie-recommender"

    done = await parent.ainvoke(
        Command(resume={"answers": [{"selected": ["action"]}]}), config=cfg
    )
    assert "__interrupt__" not in done
    assert "Genre? → Action" in done["result"]["content"]
