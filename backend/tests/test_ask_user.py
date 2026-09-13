"""Unit tests for the ``ask_user`` builtin tool (batched — ADR-0008).

No Postgres / LangGraph runtime required — we exercise the tool's pure
validation, normalisation, decision rendering, and the replay-safe batch-cap
counter directly. Interrupt suspension itself is a LangGraph integration
concern (covered by tool-approval's existing integration paths).
"""

from __future__ import annotations

from typing import Any

import pytest

from harness.tools.ask_user import (
    ASK_USER_BATCH_CAP,
    ASK_USER_MAX_QUESTIONS,
    OTHER_ID,
    SKIP_ID,
    _deterministic_request_id,
    _normalise_options,
    _normalise_questions,
    _render_decision,
    _seen_request_ids,
    _validate,
    ask_user_context,
    build_ask_user_tool,
)

# ---------------------------------------------------------------------------
# Validation — whole-batch, position-prefixed errors
# ---------------------------------------------------------------------------


def test_validate_rejects_empty_batch() -> None:
    msg = _validate([])
    assert msg is not None
    assert "1-3" in msg


def test_validate_rejects_oversized_batch() -> None:
    msg = _validate([_q(f"Q{i}?") for i in range(ASK_USER_MAX_QUESTIONS + 1)])
    assert msg is not None
    assert "1-3" in msg


def test_validate_rejects_empty_question_with_position() -> None:
    msg = _validate([_q("Q1?"), _q("")])
    assert msg is not None
    assert "question 2" in msg

    msg = _validate([_q("   ")])
    assert msg is not None
    assert "question 1" in msg


def test_validate_rejects_long_question() -> None:
    msg = _validate([_q("x" * 141)])
    assert msg is not None
    assert "140" in msg


def test_validate_requires_2_to_6_options_per_question() -> None:
    msg = _validate([_q("Q1?"), _q("Q2?", n_options=1)])
    assert msg is not None
    assert "question 2" in msg
    assert "2-6" in msg

    assert _validate([_q("Q?", n_options=7)]) is not None
    for n in (2, 3, 4, 5, 6):
        assert _validate([_q("Q?", n_options=n)]) is None


def test_validate_whole_batch_rejected_on_first_failure() -> None:
    # Question 1 is bad; the error names it even though 2 and 3 are fine.
    msg = _validate([_q("Q1?", n_options=1), _q("Q2?"), _q("Q3?")])
    assert msg is not None
    assert "question 1" in msg


# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------


def test_normalise_drops_reserved_and_duplicate_ids() -> None:
    raw = [
        {"id": "a", "label": "A"},
        {"id": "a", "label": "A2"},          # duplicate id
        {"id": SKIP_ID, "label": "Skip"},    # reserved
        {"id": OTHER_ID, "label": "Other"},  # reserved
        {"id": "b", "label": "B"},
    ]
    out = _normalise_options(raw)
    ids = [o["id"] for o in out]
    assert ids == ["a", "b"]


def test_normalise_truncates_long_labels() -> None:
    raw = [
        {"id": "a", "label": "x" * 40},
        {"id": "b", "label": "ok"},
    ]
    out = _normalise_options(raw)
    assert len(out[0]["label"]) <= 28
    assert out[0]["label"].endswith("…")


def test_normalise_defaults_value_to_label() -> None:
    out = _normalise_options([{"id": "a", "label": "Apple"}, {"id": "b", "label": "Banana"}])
    assert out[0]["value"] == "Apple"
    assert out[1]["value"] == "Banana"


def test_normalise_questions_defaults_flags() -> None:
    out = _normalise_questions([{"question": "  Q?  ", "options": _opts(2)}])
    assert out[0]["question"] == "Q?"
    assert out[0]["allow_other"] is True
    assert out[0]["multi_select"] is False


# ---------------------------------------------------------------------------
# Decision rendering — what the LLM sees as the tool result
# ---------------------------------------------------------------------------


def test_render_decision_single_question_single_select() -> None:
    questions = _normalise_questions([_q("Which one?", n_options=3)])
    out = _render_decision({"answers": [{"selected": ["opt-1"]}]}, questions)
    assert out == "User answers:\n- Which one? → Opt-1"


def test_render_decision_multi_select_joins_values() -> None:
    questions = _normalise_questions([_q("Which ones?", n_options=3)])
    out = _render_decision(
        {"answers": [{"selected": ["opt-0", "opt-2"]}]}, questions
    )
    assert out == "User answers:\n- Which ones? → Opt-0, Opt-2"


def test_render_decision_batch_renders_one_line_per_question() -> None:
    questions = _normalise_questions(
        [_q("Genres to avoid?"), _q("Languages?"), _q("Stretch tolerance?")]
    )
    out = _render_decision(
        {
            "answers": [
                {"selected": ["opt-0", "opt-1"]},
                {"selected": [SKIP_ID]},
                {"selected": [OTHER_ID], "other": "surprise me"},
            ]
        },
        questions,
    )
    lines = out.splitlines()
    assert lines[0] == "User answers:"
    assert lines[1] == "- Genres to avoid? → Opt-0, Opt-1"
    assert lines[2] == "- Languages? → declined to answer"
    assert lines[3] == '- Stretch tolerance? → Other — "surprise me"'


def test_render_decision_other_without_text_renders_declined() -> None:
    questions = _normalise_questions([_q("Q?"), _q("Q2?")])
    out = _render_decision(
        {
            "answers": [
                {"selected": [OTHER_ID], "other": ""},
                {"selected": ["opt-0"]},
            ]
        },
        questions,
    )
    assert "- Q? → declined to answer" in out


def test_render_decision_all_skipped_returns_directive() -> None:
    questions = _normalise_questions([_q("Q1?"), _q("Q2?")])
    out = _render_decision(
        {"answers": [{"selected": [SKIP_ID]}, {"selected": [SKIP_ID]}]},
        questions,
    )
    assert "declined" in out.lower()
    assert "best response" in out.lower()


def test_render_decision_malformed_returns_did_not_respond() -> None:
    questions = _normalise_questions([_q("Q?")])
    assert _render_decision(None, questions) == "User did not respond."
    assert _render_decision({}, questions) == "User did not respond."
    assert _render_decision({"answers": "not-a-list"}, questions) == "User did not respond."


def test_render_decision_length_mismatch_is_contract_violation() -> None:
    questions = _normalise_questions([_q("Q1?"), _q("Q2?")])
    out = _render_decision({"answers": [{"selected": ["opt-0"]}]}, questions)
    assert "error" in out.lower()
    assert "unanswered" in out.lower()


# ---------------------------------------------------------------------------
# Replay-safe batch cap
# ---------------------------------------------------------------------------


def test_deterministic_request_id_stable_across_calls() -> None:
    questions = _normalise_questions([_q("Q?"), _q("Q2?")])
    a = _deterministic_request_id(questions, "why")
    b = _deterministic_request_id(questions, "why")
    assert a == b


def test_deterministic_request_id_changes_with_batch_shape() -> None:
    questions = _normalise_questions([_q("Q?"), _q("Q2?")])
    base = _deterministic_request_id(questions, "why")

    # Rationale is part of the hash — a different card is a different ask.
    assert _deterministic_request_id(questions, "other reason") != base

    # Question order is preserved in the hash — reordering is a distinct batch.
    reordered = _normalise_questions([_q("Q2?"), _q("Q?")])
    assert _deterministic_request_id(reordered, "why") != base


@pytest.mark.asyncio
async def test_batch_cap_one_batch_per_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    """After ASK_USER_BATCH_CAP distinct batches, the tool short-circuits.

    Replays (same batch) don't tick the counter — verified by issuing the
    same batch twice before a genuinely new one.
    """
    # Bypass interrupt(...) so we can drive the tool synchronously.
    captured: list[dict[str, Any]] = []

    def _fake_interrupt(payload: dict[str, Any]) -> dict[str, Any]:
        captured.append(payload)
        return {"answers": [{"selected": ["opt-0"]}] * len(payload["questions"])}

    monkeypatch.setattr("harness.tools.ask_user.interrupt", _fake_interrupt)

    tool = build_ask_user_tool()
    assert ASK_USER_BATCH_CAP == 1

    with ask_user_context(call_id="cap-test", agent_name="t", agent_id="t-id"):
        # 1st distinct batch — counted.
        r1 = await tool.ainvoke({"questions": [_q("Q1?"), _q("Q2?")]})
        assert "blocked" not in r1.lower()

        # Replay of the same batch — does NOT tick the counter.
        r1_replay = await tool.ainvoke({"questions": [_q("Q1?"), _q("Q2?")]})
        assert "blocked" not in r1_replay.lower()

        # A genuinely new batch exceeds the cap — short-circuits, no interrupt.
        n_before = len(captured)
        r_capped = await tool.ainvoke({"questions": [_q("Q-OVER?")]})
        assert "blocked" in r_capped.lower()
        assert len(captured) == n_before


@pytest.mark.asyncio
async def test_rejected_batch_does_not_consume_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Validation runs before the counter — a malformed batch is free to retry."""

    def _fake_interrupt(payload: dict[str, Any]) -> dict[str, Any]:
        return {"answers": [{"selected": ["opt-0"]}] * len(payload["questions"])}

    monkeypatch.setattr("harness.tools.ask_user.interrupt", _fake_interrupt)
    tool = build_ask_user_tool()

    with ask_user_context(call_id="budget-test", agent_name="t", agent_id="t-id"):
        # Malformed batch (1 option) — rejected, budget untouched.
        out = await tool.ainvoke({"questions": [_q("Q?", n_options=1)]})
        assert "error" in out.lower()

        # Fixed batch still goes through.
        out = await tool.ainvoke({"questions": [_q("Q?")]})
        assert "blocked" not in out.lower()
        assert "error" not in out.lower()


@pytest.mark.asyncio
async def test_validation_errors_reach_tool_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bad args don't pause the graph — they return a guidance string."""
    def _fake_interrupt(_payload: dict[str, Any]) -> dict[str, Any]:
        return {"answers": [{"selected": ["a"]}]}

    monkeypatch.setattr("harness.tools.ask_user.interrupt", _fake_interrupt)
    tool = build_ask_user_tool()
    with ask_user_context(call_id="val-test", agent_name="t", agent_id="t-id"):
        out = await tool.ainvoke({"questions": [_q("")]})
        assert "error" in out.lower()
        out = await tool.ainvoke({"questions": [_q("Q?", n_options=1)]})
        assert "error" in out.lower()


@pytest.mark.asyncio
async def test_interrupt_payload_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    """The emitted payload carries the batched contract fields."""
    captured: list[dict[str, Any]] = []

    def _fake_interrupt(payload: dict[str, Any]) -> dict[str, Any]:
        captured.append(payload)
        return {"answers": [{"selected": ["opt-0"]}] * len(payload["questions"])}

    monkeypatch.setattr("harness.tools.ask_user.interrupt", _fake_interrupt)
    tool = build_ask_user_tool()

    with ask_user_context(call_id="shape-test", agent_name="movie", agent_id="m-1"):
        await tool.ainvoke(
            {"questions": [_q("Q1?"), _q("Q2?")], "rationale": "calibration"}
        )

    assert len(captured) == 1
    payload = captured[0]
    assert payload["type"] == "ask_user"
    assert payload["agent"] == "movie"
    assert payload["agent_id"] == "m-1"
    assert payload["rationale"] == "calibration"
    assert [q["question"] for q in payload["questions"]] == ["Q1?", "Q2?"]
    for q in payload["questions"]:
        assert {"question", "options", "allow_other", "multi_select"} <= set(q)


# ---------------------------------------------------------------------------
# Context manager
# ---------------------------------------------------------------------------


def test_context_manager_clears_seen_set() -> None:
    """Leaving the context drops the per-dispatch seen-set so a future
    dispatch with the same call_id starts fresh."""
    with ask_user_context(call_id="ctx-test", agent_name="t", agent_id="t-id"):
        _seen_request_ids.setdefault("ctx-test", []).append("a-fake-hash")
        assert "a-fake-hash" in _seen_request_ids["ctx-test"]
    assert "ctx-test" not in _seen_request_ids


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _opts(n: int) -> list[dict[str, Any]]:
    return [{"id": f"opt-{i}", "label": f"Opt-{i}"} for i in range(n)]


def _q(question: str, n_options: int = 2) -> dict[str, Any]:
    return {"question": question, "options": _opts(n_options)}


# ---------------------------------------------------------------------------
# Pause semantics (P6.4)
# ---------------------------------------------------------------------------


def test_seen_set_survives_a_pause_but_not_completion() -> None:
    """The dedup memo must outlive an interrupt, and only an interrupt.

    `ask_user_context` cleared it in a `finally`, and the supervisor-level
    `interrupt()` in invoke_subagent's pause loop raises straight through that
    block — so the memo was wiped at every pause. On resume the replayed batch
    looked brand new, which (a) fired a second `subagent_asked_user` timeline
    event for the same request_id and (b) reset the one-batch-per-dispatch cap,
    letting an agent ask again after every answer.
    """
    from langgraph.errors import GraphInterrupt

    from harness.tools.ask_user import _seen_request_ids, ask_user_context

    call_id = "call-pause-test"
    _seen_request_ids.pop(call_id, None)

    # Leg 1: the agent asks, then the dispatch pauses.
    with pytest.raises(GraphInterrupt):
        with ask_user_context(call_id=call_id, agent_name="a", agent_id="id"):
            _seen_request_ids.setdefault(call_id, []).append("req-1")
            raise GraphInterrupt(())

    assert _seen_request_ids.get(call_id) == ["req-1"], (
        "memo must survive the pause so the replayed batch is recognised"
    )

    # Leg 2: resumes, replays the same batch, then completes normally.
    with ask_user_context(call_id=call_id, agent_name="a", agent_id="id"):
        seen = _seen_request_ids.setdefault(call_id, [])
        assert "req-1" in seen, "replayed batch should be recognised, not re-emitted"

    assert call_id not in _seen_request_ids, "completion clears the memo"


# ---------------------------------------------------------------------------
# Sub-agent (helper) inheritance of ask_user — P9.2
# ---------------------------------------------------------------------------


def test_only_the_tool_inheriting_helper_gets_the_block() -> None:
    """Asserts deepagents' inheritance contract, which is what breaks on a bump.

    `spec.get("tools") if "tools" in spec else tools` (deepagents/graph.py:577):
    a helper receives the parent's tools — `ask_user` among them — exactly when
    its spec omits the `tools` key. So the block follows the same condition. If
    deepagents changes that rule, this test is the thing that notices.
    """
    from harness.subagent_factory import _with_ask_user_guidance
    from harness.tools.defaults import default_subagents

    specs = [
        {"name": "inherits", "system_prompt": "base"},
        {"name": "own-tools", "system_prompt": "base", "tools": []},
    ]
    out = _with_ask_user_guidance(specs)

    assert out[0]["system_prompt"].startswith("base\n\n## Asking for clarification")
    assert out[1]["system_prompt"] == "base"
    # New dicts — the caller's specs are never mutated in place.
    assert specs[0]["system_prompt"] == "base"

    inheriting = [s["name"] for s in default_subagents() if "tools" not in s]
    assert inheriting == ["general-purpose"]


def test_create_deep_agent_accepts_the_default_helper_specs() -> None:
    """The defaults list feeds EVERY agent build, and `_compile` needs a DB.

    Two things here rest on reading deepagents' source rather than on any
    published contract: that a spec with no `tools` key inherits the parent's
    (graph.py:577), and that supplying a `general-purpose` entry suppresses the
    auto-added one (graph.py:600). If either changes, every dispatch breaks —
    not just the helper — so this compiles the real thing with a fake model.
    """
    from deepagents import create_deep_agent
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
    from langchain_core.tools import tool

    from harness.tools.defaults import default_subagents

    @tool
    def marker_tool(x: str) -> str:
        """A tool only the parent declares."""
        return x

    graph = create_deep_agent(
        tools=[marker_tool],
        system_prompt="x",
        model=GenericFakeChatModel(messages=iter([])),
        subagents=default_subagents(),
    )

    task_tool = _tool_named(graph, "task")
    listed = [
        n
        for n in ("general-purpose", "research-agent", "summarizer")
        if f"- {n}:" in task_tool.description
    ]
    assert listed == ["general-purpose", "research-agent", "summarizer"]
    # A failed suppression would leave two entries by that name.
    assert task_tool.description.count("- general-purpose:") == 1

    # And the point of the whole exercise: general-purpose alone carries the
    # parent's tools. `marker_tool` stands in for ask_user, which cannot be
    # used here because it would also be matched by name in the other helpers'
    # built-in filesystem toolset.
    by_helper = {
        name: set(sub.nodes["tools"].bound.tools_by_name)
        for name, sub in _subagent_graphs(task_tool).items()
    }
    assert "marker_tool" in by_helper["general-purpose"]
    assert "marker_tool" not in by_helper["research-agent"]
    assert "marker_tool" not in by_helper["summarizer"]


def _tool_named(graph: Any, name: str) -> Any:
    return graph.nodes["tools"].bound.tools_by_name[name]


def _subagent_graphs(task_tool: Any) -> dict[str, Any]:
    """The `task` tool closes over its {name: graph} map; there is no accessor."""
    for cell in task_tool.func.__closure__ or ():
        value = cell.cell_contents
        if isinstance(value, dict) and "general-purpose" in value:
            return value
    raise AssertionError("subagent graph map not found on the task tool")


# ---------------------------------------------------------------------------
# Durable ask capture (the record that outlives the browser session)
# ---------------------------------------------------------------------------


def _ask_payload() -> dict[str, object]:
    return {
        "type": "ask_user",
        "request_id": "r1",
        "agent": "movies-agent",
        "agent_id": "a1",
        "questions": [
            {
                "question": "genre?",
                "options": [{"id": "a", "label": "Comedy", "value": "comedy"}],
                "allow_other": False,
                "multi_select": False,
            }
        ],
        "rationale": "needs taste",
    }


def test_record_ask_captures_both_halves() -> None:
    from harness.subagent_dispatch import _record_ask

    asks: list[dict[str, object]] = []
    _record_ask(asks, _ask_payload(), {"answers": [{"selected": ["a"]}]})

    assert len(asks) == 1
    assert asks[0]["request_id"] == "r1"
    assert asks[0]["answers"] == [{"selected": ["a"]}]


def test_record_ask_ignores_tool_approval() -> None:
    """An approval is not a question with an answer."""
    from harness.subagent_dispatch import _record_ask

    asks: list[dict[str, object]] = []
    _record_ask(asks, {"type": "tool_approval", "tool_name": "rm"}, {"approved": True})
    assert asks == []


def test_record_ask_is_replay_safe() -> None:
    """The node re-runs from the top on every resume leg, so this is reached
    once per leg — the same batch must not be recorded twice."""
    from harness.subagent_dispatch import _record_ask

    asks: list[dict[str, object]] = []
    for _ in range(3):
        _record_ask(asks, _ask_payload(), {"answers": [{"selected": ["a"]}]})
    assert len(asks) == 1


def test_record_ask_distinguishes_no_answers_from_answered_nothing() -> None:
    from harness.subagent_dispatch import _record_ask

    skipped: list[dict[str, object]] = []
    _record_ask(skipped, _ask_payload(), {"answers": [{"selected": ["__skip__"]}]})
    assert skipped[0]["answers"] == [{"selected": ["__skip__"]}]

    junk: list[dict[str, object]] = []
    _record_ask(junk, _ask_payload(), "not an answer payload")
    assert junk[0]["answers"] is None
