"""Unit tests for chat-time model override + forced-agent helpers.

Covers the pure/mostly-pure supervisor helpers introduced for the composer's
model-override and agent-routing controls. The DB-backed
``build_with_model_override`` and the full ``router_node`` graph flow are
exercised end-to-end (see the plan's verification section); here we lock the
config parsing, the latest-human extraction, and the resolve-or-fall-back
policy that governs whether an override bites at all.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from harness import supervisor
from harness.router_prompt import PlanLLM, TaskSpecLLM
from harness.subagent_factory import SubagentBuild
from harness.supervisor import (
    _forced_plan,
    _latest_human_text,
    _read_overrides,
    _resolve_override_model,
    build_supervisor,
)


@pytest.fixture(autouse=True)
def _clear_override_cache() -> None:
    supervisor._override_model_cache.clear()
    supervisor._cache.clear()


# ---------------------------------------------------------------------------
# _read_overrides
# ---------------------------------------------------------------------------


def test_read_overrides_extracts_all_three_fields() -> None:
    cfg = {
        "configurable": {
            "owner_id": "me",
            "override_provider": "openai",
            "override_model": "gpt-4o",
            "forced_agent": "research-agent",
        }
    }
    assert _read_overrides(cfg) == ("openai", "gpt-4o", "research-agent")


def test_read_overrides_defaults_to_empty_strings() -> None:
    assert _read_overrides({"configurable": {"owner_id": "me"}}) == ("", "", "")
    assert _read_overrides({}) == ("", "", "")
    assert _read_overrides(None) == ("", "", "")


# ---------------------------------------------------------------------------
# _latest_human_text
# ---------------------------------------------------------------------------


def test_latest_human_text_returns_last_human_turn() -> None:
    history = [
        HumanMessage(content="first"),
        AIMessage(content="reply"),
        HumanMessage(content="second"),
    ]
    assert _latest_human_text(history) == "second"


def test_latest_human_text_ignores_non_human_and_empty() -> None:
    assert _latest_human_text([SystemMessage(content="sys"), AIMessage(content="ai")]) == ""
    assert _latest_human_text([]) == ""


# ---------------------------------------------------------------------------
# _forced_plan — user-pinned agent bypasses the router LLM
# ---------------------------------------------------------------------------


def test_forced_plan_synthesizes_single_task_delegate() -> None:
    history = [HumanMessage(content="recommend a movie")]
    plan = _forced_plan("movie-recommender", history)

    assert plan["mode"] == "delegate"
    assert plan["rationale"] == "forced by user selection"
    # Exactly one stage, one task, targeting the forced agent with the user turn.
    assert len(plan["stages"]) == 1
    assert len(plan["stages"][0]) == 1
    task = plan["stages"][0][0]
    assert task["agent_name"] == "movie-recommender"
    assert task["task"] == "recommend a movie"
    assert task["depends_on_stages"] == []
    # A sealed call_id must be present so HITL resume reuses the checkpoint_ns.
    assert isinstance(task["call_id"], str) and len(task["call_id"]) == 32


def test_forced_plan_call_ids_are_unique_per_turn() -> None:
    history = [HumanMessage(content="hi")]
    a = _forced_plan("agent", history)["stages"][0][0]["call_id"]
    b = _forced_plan("agent", history)["stages"][0][0]["call_id"]
    assert a != b


# ---------------------------------------------------------------------------
# _resolve_override_model — validate-by-(provider, model) or fall back
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_override_model_none_when_unpaired() -> None:
    # A model without a provider (or vice-versa) is not a valid override.
    assert await _resolve_override_model("me", "", "gpt-4o") is None
    assert await _resolve_override_model("me", "openai", "") is None


@pytest.mark.asyncio
async def test_resolve_override_model_falls_back_when_disabled(monkeypatch) -> None:
    async def _not_enabled(owner: str, provider: str, model: str) -> bool:
        return False

    calls: list[tuple[str, str, str]] = []

    async def _build(owner: str, provider: str, model: str, params=None):  # pragma: no cover
        calls.append((owner, provider, model))
        return object()

    monkeypatch.setattr(supervisor.model_registry, "is_enabled", _not_enabled)
    monkeypatch.setattr(supervisor.model_registry, "build_chat_model", _build)

    # Disabled/unknown pair → None (caller uses its default), never built.
    assert await _resolve_override_model("me", "openai", "ghost-model") is None
    assert calls == []


@pytest.mark.asyncio
async def test_resolve_override_model_builds_and_memoises(monkeypatch) -> None:
    async def _enabled(owner: str, provider: str, model: str) -> bool:
        return True

    build_calls: list[tuple[str, str, str]] = []
    sentinel = object()

    async def _build(owner: str, provider: str, model: str, params=None):
        build_calls.append((owner, provider, model))
        return sentinel

    monkeypatch.setattr(supervisor.model_registry, "is_enabled", _enabled)
    monkeypatch.setattr(supervisor.model_registry, "build_chat_model", _build)

    first = await _resolve_override_model("me", "anthropic", "claude-opus-4-8")
    second = await _resolve_override_model("me", "anthropic", "claude-opus-4-8")

    assert first is sentinel
    assert second is sentinel
    # Memoised per (user, provider, model): built exactly once across two calls.
    assert build_calls == [("me", "anthropic", "claude-opus-4-8")]


# ---------------------------------------------------------------------------
# In-process graph integration — builds the REAL supervisor graph and drives a
# turn through it, faking only the leaf boundaries (default model, subagent
# invoke, checkpointer, post-turn extract). This exercises the actual wiring:
# router_node reading get_config(), the forced-agent branch, fan_out, and
# run_subagent_node's override rebuild + dispatch.
# ---------------------------------------------------------------------------

_AGENT_NAME = "movie-recommender"


class _FakeChat:
    """Stand-in chat model. Raises if invoked when `plan` is None — that's how
    we prove the router LLM was (or wasn't) called."""

    def __init__(self, plan: PlanLLM | None, tag: str) -> None:
        self._plan = plan
        self.tag = tag
        self.ainvoke_calls: list[Any] = []

    def with_structured_output(self, _cls: Any) -> _FakeChat:
        return self

    async def ainvoke(self, msgs: Any) -> PlanLLM:
        self.ainvoke_calls.append(msgs)
        if self._plan is None:
            raise AssertionError(f"{self.tag} model must not be invoked this turn")
        return self._plan


def _install_common_fakes(monkeypatch: Any, default_model: _FakeChat) -> dict[str, Any]:
    """Patch every DB/network/model boundary build_supervisor touches, leaving
    the graph logic itself real. Returns a dict that captures what the subagent
    dispatch received."""
    captured: dict[str, Any] = {}

    async def _settings(_uid: str) -> dict[str, Any]:
        return {"supervisor_model": "sup-model", "routing_prompt": "", "updated_at": datetime.now(UTC)}

    async def _visible(_uid: str) -> list[str]:
        return ["aid-1"]

    async def _build_subagent(_aid: str) -> SubagentBuild:
        return SubagentBuild(
            id="aid-1", owner_id="me", name=_AGENT_NAME,
            description="recommends movies", graph="OWN_GRAPH", version=1,
        )

    async def _ckpt() -> None:
        return None

    async def _default_model(_uid: str, _model: str, _params: Any = None) -> _FakeChat:
        return default_model

    async def _invoke_subagent(*, build: SubagentBuild, task: str, parent_cfg: Any, call_id: str) -> dict[str, Any]:
        captured["build"] = build
        captured["task"] = task
        return {"agent_name": build.name, "agent_id": build.id, "content": "CANNED", "call_id": call_id}

    monkeypatch.setattr(supervisor, "_load_supervisor_settings", _settings)
    monkeypatch.setattr(supervisor, "_list_visible_agents", _visible)
    monkeypatch.setattr(supervisor, "build_subagent", _build_subagent)
    monkeypatch.setattr(supervisor, "get_checkpointer", _ckpt)
    monkeypatch.setattr(supervisor.model_registry, "build_model_for", _default_model)
    monkeypatch.setattr(supervisor, "invoke_subagent", _invoke_subagent)
    # Post-turn fact extraction hits the memory server — no-op it in tests.
    monkeypatch.setattr(supervisor, "_schedule_post_turn_extract", lambda **_k: None)
    return captured


def _router_events(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in (result.get("activity_log") or []) if e.get("kind") == "router_decided"]


@pytest.mark.asyncio
async def test_forced_agent_skips_router_llm_and_dispatches(monkeypatch: Any) -> None:
    # Default model raises if invoked → proves the router LLM never ran.
    default_model = _FakeChat(plan=None, tag="default")
    captured = _install_common_fakes(monkeypatch, default_model)

    graph = await build_supervisor("me")
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="recommend a movie")]},
        config={"configurable": {"owner_id": "me", "thread_id": "t1", "forced_agent": _AGENT_NAME}},
    )

    # Router LLM was skipped entirely.
    assert default_model.ainvoke_calls == []
    # Router decision was the forced synthesis.
    evts = _router_events(result)
    assert evts and evts[-1]["mode"] == "delegate"
    assert evts[-1]["rationale"] == "forced by user selection"
    # The forced agent was dispatched with the user's turn, answer passed through.
    assert captured["build"].name == _AGENT_NAME
    assert captured["task"] == "recommend a movie"
    assert result["messages"][-1].content == "CANNED"


@pytest.mark.asyncio
async def test_forced_agent_with_model_override_cascades_to_subagent(monkeypatch: Any) -> None:
    default_model = _FakeChat(plan=None, tag="default")
    captured = _install_common_fakes(monkeypatch, default_model)

    async def _enabled(_o: str, _p: str, _m: str) -> bool:
        return True

    async def _build_chat(_o: str, _p: str, _m: str, _params: Any = None) -> _FakeChat:
        return _FakeChat(plan=None, tag="override")

    override_builds: list[tuple[str, str, str]] = []

    async def _build_override(agent_id: str, provider: str, model: str) -> str:
        override_builds.append((str(agent_id), provider, model))
        return "OVERRIDE_GRAPH"

    monkeypatch.setattr(supervisor.model_registry, "is_enabled", _enabled)
    monkeypatch.setattr(supervisor.model_registry, "build_chat_model", _build_chat)
    monkeypatch.setattr(supervisor, "build_with_model_override", _build_override)

    graph = await build_supervisor("me")
    await graph.ainvoke(
        {"messages": [HumanMessage(content="recommend a movie")]},
        config={"configurable": {
            "owner_id": "me", "thread_id": "t2", "forced_agent": _AGENT_NAME,
            "override_provider": "openai", "override_model": "gpt-5.4",
        }},
    )

    # The subagent was rebuilt on the override (provider, model) and that graph
    # is what got dispatched — the cascade the user asked for.
    assert override_builds == [("aid-1", "openai", "gpt-5.4")]
    assert captured["build"].graph == "OVERRIDE_GRAPH"


@pytest.mark.asyncio
async def test_auto_route_uses_override_model_for_router(monkeypatch: Any) -> None:
    # Default model raises if used → success proves the OVERRIDE model routed.
    default_model = _FakeChat(plan=None, tag="default")
    captured = _install_common_fakes(monkeypatch, default_model)

    delegate_plan = PlanLLM(
        mode="delegate",
        stages=[[TaskSpecLLM(agent_name=_AGENT_NAME, task="recommend a movie", depends_on_stages=[])]],
        rationale="override routed",
    )
    override_model = _FakeChat(plan=delegate_plan, tag="override")

    async def _enabled(_o: str, _p: str, _m: str) -> bool:
        return True

    async def _build_chat(_o: str, _p: str, _m: str, _params: Any = None) -> _FakeChat:
        return override_model

    # In auto-route the override also cascades into the dispatched subagent.
    async def _build_override(agent_id: str, provider: str, model: str) -> str:
        return "OVERRIDE_GRAPH"

    monkeypatch.setattr(supervisor.model_registry, "is_enabled", _enabled)
    monkeypatch.setattr(supervisor.model_registry, "build_chat_model", _build_chat)
    monkeypatch.setattr(supervisor, "build_with_model_override", _build_override)

    graph = await build_supervisor("me")
    result = await graph.ainvoke(
        {"messages": [HumanMessage(content="recommend a movie")]},
        config={"configurable": {
            "owner_id": "me", "thread_id": "t3",
            "override_provider": "anthropic", "override_model": "claude-x",
        }},
    )

    # Override model did the routing; default was never touched.
    assert len(override_model.ainvoke_calls) == 1
    assert default_model.ainvoke_calls == []
    # And it cascaded into the dispatched subagent.
    assert captured["build"].name == _AGENT_NAME
    assert captured["build"].graph == "OVERRIDE_GRAPH"
    assert result["messages"][-1].content == "CANNED"
