"""Unit tests for the ``ask_user`` builtin tool (ADR-0008 batch shape).

No Postgres / LangGraph runtime required — we exercise the tool's pure
validation, normalisation, decision rendering, and the replay-safe batch
cap counter directly. Interrupt suspension itself is a LangGraph
integration concern (covered by tool-approval's existing integration
paths and the new ``/agents/test`` integration test).
"""

from __future__ import annotations

from typing import Any

import pytest

from harness.tools.ask_user import (
    ASK_USER_BATCH_CAP,
    MAX_QUESTION_CHARS,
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
# Helpers
# ---------------------------------------------------------------------------


def _opts(n: int) -> list[dict[str, Any]]:
    return [{"id": f"opt-{i}", "label": f"Opt-{i}"} for i in range(n)]


def _q(
    question: str = "Q?",
    n_opts: int = 3,
    *,
    allow_other: bool = True,
    multi_select: bool = False,
) -> dict[str, Any]:
    """Build one question entry."""
    return {
        "question": question,
        "options": _opts(n_opts),
        "allow_other": allow_other,
        "multi_select": multi_select,
    }


def _batch(*qs: dict[str, Any]) -> list[dict[str, Any]]:
    return list(qs)


def _ainvoke_args(
    *qs: dict[str, Any], rationale: str = ""
) -> dict[str, Any]:
    """Build the tool.ainvoke({...}) argument dict for a batch."""
    return {"questions": list(qs), "rationale": rationale}


# ---------------------------------------------------------------------------
# Validation — batch shape
# ---------------------------------------------------------------------------


def test_validate_rejects_non_list_questions() -> None:
    assert _validate("not-a-list") is not None  # type: ignore[arg-type]
    assert _validate(None) is not None  # type: ignore[arg-type]


def test_validate_rejects_empty_batch() -> None:
    msg = _validate([])
    assert msg is not None
    assert "1-3" in msg


def test_validate_rejects_oversized_batch() -> None:
    msg = _validate(_batch(_q(), _q(), _q(), _q()))
    assert msg is not None
    assert "1-3" in msg


def test_validate_accepts_1_to_3_questions() -> None:
    for n in (1, 2, 3):
        assert _validate(_batch(*[_q() for _ in range(n)])) is None


def test_validate_rejects_empty_question_inside_batch() -> None:
    msg = _validate(_batch(_q(question="ok"), _q(question="   ")))
    assert msg is not None
    assert "question 2" in msg


def test_validate_rejects_long_question_inside_batch() -> None:
    msg = _validate(_batch(_q(question="x" * (MAX_QUESTION_CHARS + 1))))
    assert msg is not None
    assert "question 1" in msg
    assert str(MAX_QUESTION_CHARS) in msg


def test_validate_requires_2_to_6_options_per_question() -> None:
    # Underflow on Q1.
    assert _validate(_batch({**_q(), "options": _opts(1)})) is not None
    # Overflow on Q2 (Q1 is fine).
    msg = _validate(_batch(_q(), {**_q(), "options": _opts(7)}))
    assert msg is not None
    assert "question 2" in msg
    # Boundary values are all valid.
    for n in (2, 3, 4, 5, 6):
        assert _validate(_batch({**_q(), "options": _opts(n)})) is None


# ---------------------------------------------------------------------------
# Normalisation — options (still per-question concern)
# ---------------------------------------------------------------------------


def test_normalise_options_drops_reserved_and_duplicate_ids() -> None:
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


def test_normalise_options_truncates_long_labels() -> None:
    raw = [
        {"id": "a", "label": "x" * 40},
        {"id": "b", "label": "ok"},
    ]
    out = _normalise_options(raw)
    assert len(out[0]["label"]) <= 28
    assert out[0]["label"].endswith("…")


def test_normalise_options_defaults_value_to_label() -> None:
    out = _normalise_options([{"id": "a", "label": "Apple"}, {"id": "b", "label": "Banana"}])
    assert out[0]["value"] == "Apple"
    assert out[1]["value"] == "Banana"


def test_normalise_questions_preserves_order_and_per_question_flags() -> None:
    raw = _batch(
        _q(question="Q1?", multi_select=True, allow_other=False),
        _q(question="Q2?", multi_select=False, allow_other=True),
    )
    out = _normalise_questions(raw)
    assert [q["question"] for q in out] == ["Q1?", "Q2?"]
    assert out[0]["multi_select"] is True
    assert out[0]["allow_other"] is False
    assert out[1]["multi_select"] is False
    assert out[1]["allow_other"] is True


# ---------------------------------------------------------------------------
# Decision rendering — what the LLM sees as the tool result
# ---------------------------------------------------------------------------


def _normalised_q(**overrides: Any) -> dict[str, Any]:
    """Build a normalised question (post _normalise_questions) for render tests."""
    base = {
        "question": "Q?",
        "options": _normalise_options(_opts(3)),
        "allow_other": True,
        "multi_select": False,
    }
    base.update(overrides)
    return base


def test_render_decision_single_question_single_select() -> None:
    questions = [_normalised_q(question="Pick one?")]
    out = _render_decision({"answers": [{"selected": ["opt-1"]}]}, questions)
    assert out == "User answers:\n- Pick one? → Opt-1"


def test_render_decision_single_question_multi_select() -> None:
    questions = [_normalised_q(question="Pick many?", multi_select=True)]
    out = _render_decision(
        {"answers": [{"selected": ["opt-0", "opt-2"]}]}, questions
    )
    assert out == "User answers:\n- Pick many? → Opt-0, Opt-2"


def test_render_decision_batch_of_three_mixed() -> None:
    questions = [
        _normalised_q(question="Avoid?", multi_select=True),
        _normalised_q(question="Languages?", multi_select=True),
        _normalised_q(question="Stretch?"),
    ]
    out = _render_decision(
        {
            "answers": [
                {"selected": ["opt-0", "opt-1"]},
                {"selected": [SKIP_ID]},
                {"selected": [OTHER_ID], "other": "experimental"},
            ]
        },
        questions,
    )
    assert "Avoid? → Opt-0, Opt-1" in out
    assert "Languages? → declined to answer" in out
    assert 'Stretch? → Other — "experimental"' in out
    assert out.startswith("User answers:\n")
    # One bullet per question.
    assert out.count("\n- ") == 3


def test_render_decision_other_without_text_falls_through_per_question() -> None:
    questions = [_normalised_q(question="Pick?")]
    out = _render_decision({"answers": [{"selected": [OTHER_ID], "other": ""}]}, questions)
    assert out == "User answers:\n- Pick? → no response"


def test_render_decision_skip_per_question() -> None:
    questions = [_normalised_q(question="Pick?")]
    out = _render_decision({"answers": [{"selected": [SKIP_ID]}]}, questions)
    assert "declined to answer" in out.lower()


def test_render_decision_malformed_returns_did_not_respond() -> None:
    questions = [_normalised_q()]
    assert _render_decision(None, questions) == "User did not respond."
    assert _render_decision({}, questions) == "User did not respond."
    assert _render_decision({"answers": "not-a-list"}, questions) == "User did not respond."


def test_render_decision_missing_trailing_answers_marked_no_response() -> None:
    questions = [_normalised_q(question="Q1?"), _normalised_q(question="Q2?")]
    # Frontend sends only one answer for a two-question batch — defensive
    # behaviour: render the missing one as "no response" rather than crash.
    out = _render_decision({"answers": [{"selected": ["opt-0"]}]}, questions)
    assert "Q1? → Opt-0" in out
    assert "Q2? → no response" in out


# ---------------------------------------------------------------------------
# Replay-safe request_id derivation — emit-order, not sorted
# ---------------------------------------------------------------------------


def test_deterministic_request_id_stable_across_calls() -> None:
    questions = _normalise_questions(_batch(_q("Q1?"), _q("Q2?")))
    a = _deterministic_request_id(questions, "context")
    b = _deterministic_request_id(questions, "context")
    assert a == b


def test_deterministic_request_id_changes_with_question_order() -> None:
    """Re-ordering questions produces a distinct batch — sorting would
    incorrectly conflate them. ADR-0008 explicitly forbids sorting."""
    q1, q2 = _q("Q1?"), _q("Q2?")
    forward = _normalise_questions(_batch(q1, q2))
    reversed_ = _normalise_questions(_batch(q2, q1))
    assert _deterministic_request_id(forward, "") != _deterministic_request_id(reversed_, "")


def test_deterministic_request_id_changes_with_rationale() -> None:
    questions = _normalise_questions(_batch(_q()))
    a = _deterministic_request_id(questions, "one")
    b = _deterministic_request_id(questions, "two")
    assert a != b


def test_deterministic_request_id_changes_with_multi_select_flip() -> None:
    questions = _normalise_questions(_batch(_q(multi_select=False)))
    a = _deterministic_request_id(questions, "")
    questions[0]["multi_select"] = True
    b = _deterministic_request_id(questions, "")
    assert a != b


# ---------------------------------------------------------------------------
# Batch cap — one batch per dispatch
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_batch_cap_after_distinct_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    """After ASK_USER_BATCH_CAP distinct batches, the tool short-circuits.

    Replays (same batch args) don't tick the counter — verified by
    issuing the same batch twice before attempting a new one.
    """
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "harness.tools.ask_user.interrupt",
        lambda payload: (
            captured.append(payload),
            {"answers": [{"selected": ["opt-0"]}]},
        )[1],
    )

    tool = build_ask_user_tool("ask the user clarifying questions")

    with ask_user_context(call_id="cap-test", agent_name="t", agent_id="t-id"):
        # 1st batch — counted.
        r1 = await tool.ainvoke(_ainvoke_args(_q("Q1?")))
        assert "blocked" not in r1.lower()

        # Replay of batch 1 — does NOT tick the counter.
        r1_replay = await tool.ainvoke(_ainvoke_args(_q("Q1?")))
        assert "blocked" not in r1_replay.lower()

        # 2nd distinct batch exceeds the cap (= 1) — short-circuits.
        n_before = len(captured)
        r_capped = await tool.ainvoke(_ainvoke_args(_q("Q2?")))
        assert "blocked" in r_capped.lower()
        # No new interrupt fired for the capped call.
        assert len(captured) == n_before

    # Sanity: the cap is what we think it is.
    assert ASK_USER_BATCH_CAP == 1


@pytest.mark.asyncio
async def test_malformed_batch_does_not_consume_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR-0008: whole-batch validation runs BEFORE hash+counter. A
    rejected batch leaves the budget intact so the model can fix and retry."""
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "harness.tools.ask_user.interrupt",
        lambda payload: (
            captured.append(payload),
            {"answers": [{"selected": ["opt-0"]}]},
        )[1],
    )
    tool = build_ask_user_tool("ask the user clarifying questions")

    with ask_user_context(call_id="recovery", agent_name="t", agent_id="t-id"):
        # Malformed: 1 option (under the 2-option minimum). Whole-batch reject.
        out = await tool.ainvoke(
            _ainvoke_args({**_q(), "options": _opts(1)})
        )
        assert "error" in out.lower()
        assert len(captured) == 0  # No interrupt for a rejected batch.

        # Same dispatch, well-formed batch — should still be allowed
        # because the rejected one didn't tick the counter.
        out2 = await tool.ainvoke(_ainvoke_args(_q("Q-after-fix?")))
        assert "blocked" not in out2.lower()
        assert len(captured) == 1


@pytest.mark.asyncio
async def test_validation_errors_reach_tool_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bad args don't pause the graph — they return a guidance string
    the LLM can act on."""
    monkeypatch.setattr(
        "harness.tools.ask_user.interrupt",
        lambda _payload: {"answers": [{"selected": ["opt-0"]}]},
    )
    tool = build_ask_user_tool("ask the user clarifying questions")
    with ask_user_context(call_id="val-test", agent_name="t", agent_id="t-id"):
        # Empty question text in the only question.
        out = await tool.ainvoke(
            _ainvoke_args({**_q(), "question": ""})
        )
        assert "error" in out.lower()

        # Under-min options.
        out = await tool.ainvoke(
            _ainvoke_args({**_q(), "options": _opts(1)})
        )
        assert "error" in out.lower()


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
