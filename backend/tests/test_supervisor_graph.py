"""End-to-end tests for the supervisor graph itself.

Nothing imported ``build_supervisor`` before this file existed, so the graph's
own wiring had no coverage: the gather over agent builds, the router's
unknown-agent fallback, ``emit_final``'s no-re-polish rule, and the dispatch
error path were all reachable only by running the real app against Postgres and
a provider key.

These run with neither. The ``supervisor_env`` fixture (conftest) fakes every
I/O boundary; subagents are real ``StateGraph``s compiled without a
checkpointer, exactly as ``subagent_factory._compile`` builds them.
"""

from __future__ import annotations

from typing import Annotated, Any, TypedDict

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from harness import subagent_dispatch, supervisor
from harness.router_prompt import PlanLLM, TaskSpecLLM
from harness.subagent_factory import SubagentBuild


@pytest.fixture(autouse=True)
def _stub_version_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip the lock-config-per-thread snapshot (needs the runtime thread store)."""

    async def _noop(thread_id: str, agent_id: str, current_version: int) -> int:
        return current_version

    monkeypatch.setattr(subagent_dispatch, "_ensure_version_snapshot", _noop)


class _SubState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


def _answering_subagent(answer: str) -> Any:
    async def node(state: _SubState) -> dict[str, Any]:
        return {"messages": [AIMessage(content=answer)]}

    g: StateGraph = StateGraph(_SubState)
    g.add_node("answer", node)
    g.add_edge(START, "answer")
    g.add_edge("answer", END)
    return g.compile()


def _named_build(agent_id: str, name: str, graph: Any) -> SubagentBuild:
    return SubagentBuild(
        id=agent_id,
        owner_id="me",
        name=name,
        description=f"{name} specialist",
        graph=graph,
        version=1,
    )


def _delegate_plan(*names: str) -> PlanLLM:
    """One stage, one task per name — the parallel shape."""
    return PlanLLM(
        mode="delegate",
        stages=[[TaskSpecLLM(agent_name=n, task=f"do {n} work") for n in names]],
        rationale="test plan",
    )


# ---------------------------------------------------------------------------
# Compile path
# ---------------------------------------------------------------------------


async def test_build_supervisor_compiles_without_a_checkpointer(
    supervisor_env: Any,
) -> None:
    """The Agent Server injects the checkpointer; the graph must not carry one.

    ``langgraph_api.graph`` overwrites ``graph.checkpointer`` on every run for a
    factory graph, so a compiled-in ``AsyncPostgresSaver`` is dead weight — a
    second connection pool and a duplicate ``setup()`` creating tables nobody
    reads.

    Both assertions are load-bearing. ``checkpointer is None`` alone passes for
    the wrong reason: if the ``build_model_for`` patch ever misses,
    ``build_supervisor`` catches ``UnknownModelError`` and returns the
    unconfigured stub graph, which also compiles with whatever it was handed.
    The node-set assertion proves we got past that branch into the real graph.
    """
    supervisor_env(PlanLLM(mode="chitchat", stages=[], rationale=""))

    graph = await supervisor.build_supervisor(user_id="me")

    assert set(graph.nodes) >= {"router", "run_subagent", "emit_final"}
    assert graph.checkpointer is None


async def test_supervisor_accepts_an_injected_checkpointer(
    supervisor_env: Any,
) -> None:
    """The kwarg is what lets tests drive a thread across turns."""
    supervisor_env(PlanLLM(mode="chitchat", stages=[], rationale=""))
    saver = InMemorySaver()

    graph = await supervisor.build_supervisor(user_id="me", checkpointer=saver)

    assert graph.checkpointer is not None


# ---------------------------------------------------------------------------
# Delegate path
# ---------------------------------------------------------------------------


async def test_delegate_emits_the_subagent_answer_verbatim(
    supervisor_env: Any,
) -> None:
    """``emit_final`` is non-LLM: a single specialist's answer passes through.

    This pins the no-re-polish rule that motivated the v1.1 router-plan-dispatch
    rewrite — the v1.0 ReAct supervisor rewrote specialist answers.
    """
    build = _named_build("agent-1", "movie-agent", _answering_subagent("here are 3 movies"))
    supervisor_env(_delegate_plan("movie-agent"), builds=[build])

    graph = await supervisor.build_supervisor(user_id="me", checkpointer=InMemorySaver())
    out = await graph.ainvoke(
        {"messages": [HumanMessage(content="recommend a movie")]},
        config={"configurable": {"thread_id": "t-delegate"}},
    )

    final = out["messages"][-1]
    assert final.content == "here are 3 movies"
    assert final.additional_kwargs["source"] == "subagent_passthrough"


async def test_chitchat_replies_without_touching_a_subagent(
    supervisor_env: Any,
) -> None:
    supervisor_env(PlanLLM(mode="chitchat", stages=[], rationale="greeting"), reply="hello!")

    graph = await supervisor.build_supervisor(user_id="me", checkpointer=InMemorySaver())
    out = await graph.ainvoke(
        {"messages": [HumanMessage(content="hi")]},
        config={"configurable": {"thread_id": "t-chitchat"}},
    )

    final = out["messages"][-1]
    assert final.content == "hello!"
    assert final.additional_kwargs["source"] == "supervisor_chitchat"


async def test_unknown_agent_in_plan_falls_back_to_chitchat(
    supervisor_env: Any,
) -> None:
    """A hallucinated agent name must not reach dispatch."""
    supervisor_env(_delegate_plan("no-such-agent"), builds=[], reply="not sure")

    graph = await supervisor.build_supervisor(user_id="me", checkpointer=InMemorySaver())
    out = await graph.ainvoke(
        {"messages": [HumanMessage(content="do something")]},
        config={"configurable": {"thread_id": "t-unknown"}},
    )

    assert out["messages"][-1].additional_kwargs["source"] == "supervisor_chitchat"


# ---------------------------------------------------------------------------
# Build isolation
# ---------------------------------------------------------------------------


def test_settle_builds_keeps_the_healthy_agents() -> None:
    """One broken agent must not remove the others from the registry."""
    good = _named_build("a", "movie-agent", _answering_subagent("ok"))

    builds, errors = supervisor._settle_builds(
        ["a", "b"], [good, RuntimeError("model gone from catalog")]
    )

    assert [b.name for b in builds] == ["movie-agent"]
    assert errors == {"b": "RuntimeError: model gone from catalog"}


async def test_a_failing_agent_build_does_not_break_the_supervisor(
    supervisor_env: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The realistic trigger: an agent whose model was removed from the catalog.

    ``build_chat_model`` now raises ``UnknownModelError`` for a disabled or
    deleted model instead of silently falling back to a sibling model's key. That
    makes a stale agent config fail its own build — which, before the gather was
    isolated, took the entire supervisor down with it and left chat dead for
    every agent.
    """
    healthy = _named_build("a", "movie-agent", _answering_subagent("here are 3 movies"))
    supervisor_env(_delegate_plan("movie-agent"), builds=[healthy])

    # Two visible agents; the second one's build blows up.
    async def _agents(_u: str) -> list[str]:
        return ["a", "broken"]

    async def _build(aid: Any) -> Any:
        if str(aid) == "broken":
            raise LookupError("model 'ghost-model' is not enabled in the catalog")
        return healthy

    monkeypatch.setattr(supervisor, "_list_visible_agents", _agents)
    monkeypatch.setattr(supervisor, "build_subagent", _build)

    graph = await supervisor.build_supervisor(user_id="me", checkpointer=InMemorySaver())
    out = await graph.ainvoke(
        {"messages": [HumanMessage(content="recommend a movie")]},
        config={"configurable": {"thread_id": "t-partial-build"}},
    )

    assert out["messages"][-1].content == "here are 3 movies"
