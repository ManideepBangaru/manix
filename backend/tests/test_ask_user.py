"""Unit tests for the ``ask_user`` builtin tool.

No Postgres / LangGraph runtime required — we exercise the tool's pure
validation, normalisation, decision rendering, and the replay-safe hard-cap
counter directly. Interrupt suspension itself is a LangGraph integration
concern (covered by tool-approval's existing integration paths).
"""

from __future__ import annotations

from typing import Any

import pytest

from harness.tools.ask_user import (
    ASK_USER_HARD_CAP,
    OTHER_ID,
    SKIP_ID,
    _deterministic_request_id,
    _normalise_options,
    _render_decision,
    _seen_request_ids,
    _validate,
    ask_user_context,
    build_ask_user_tool,
)

# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_validate_rejects_empty_question() -> None:
    assert _validate("", _opts(2)) is not None
    assert _validate("   ", _opts(2)) is not None


def test_validate_rejects_long_question() -> None:
    msg = _validate("x" * 141, _opts(2))
    assert msg is not None
    assert "140" in msg


def test_validate_requires_2_to_6_options() -> None:
    assert _validate("Q?", _opts(1)) is not None
    assert _validate("Q?", _opts(7)) is not None
    for n in (2, 3, 4, 5, 6):
        assert _validate("Q?", _opts(n)) is None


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


# ---------------------------------------------------------------------------
# Decision rendering — what the LLM sees as the tool result
# ---------------------------------------------------------------------------


def test_render_decision_single_select() -> None:
    options = _normalise_options(_opts(3))
    out = _render_decision({"selected": ["opt-1"]}, options)
    assert out == "User selected: Opt-1"


def test_render_decision_multi_select() -> None:
    options = _normalise_options(_opts(3))
    out = _render_decision({"selected": ["opt-0", "opt-2"]}, options)
    assert out == "User selected: Opt-0, Opt-2"


def test_render_decision_other_with_text() -> None:
    options = _normalise_options(_opts(2))
    out = _render_decision(
        {"selected": [OTHER_ID], "other": "something specific"},
        options,
    )
    assert 'Other — "something specific"' in out


def test_render_decision_other_without_text_falls_through() -> None:
    options = _normalise_options(_opts(2))
    out = _render_decision({"selected": [OTHER_ID], "other": ""}, options)
    assert out == "User did not respond."


def test_render_decision_skip_returns_directive() -> None:
    options = _normalise_options(_opts(2))
    out = _render_decision({"selected": [SKIP_ID]}, options)
    assert "declined" in out.lower()


def test_render_decision_malformed_returns_did_not_respond() -> None:
    options = _normalise_options(_opts(2))
    assert _render_decision(None, options) == "User did not respond."
    assert _render_decision({}, options) == "User did not respond."
    assert _render_decision({"selected": "not-a-list"}, options) == "User did not respond."


# ---------------------------------------------------------------------------
# Replay-safe hard cap
# ---------------------------------------------------------------------------


def test_deterministic_request_id_stable_across_calls() -> None:
    options = _normalise_options(_opts(2))
    a = _deterministic_request_id("Q?", options, True, False)
    b = _deterministic_request_id("Q?", options, True, False)
    assert a == b


def test_deterministic_request_id_changes_with_args() -> None:
    options = _normalise_options(_opts(2))
    a = _deterministic_request_id("Q?", options, True, False)
    b = _deterministic_request_id("Q?", options, False, False)
    assert a != b


@pytest.mark.asyncio
async def test_hard_cap_after_distinct_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    """After ASK_USER_HARD_CAP distinct asks, the tool short-circuits.

    Replays (same args) don't tick the counter — verified by issuing the
    same question twice between two distinct ones.
    """
    # Bypass interrupt(...) so we can drive the tool synchronously.
    captured: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "harness.tools.ask_user.interrupt",
        lambda payload: (captured.append(payload), {"selected": ["opt-0"]})[1],
    )

    tool = build_ask_user_tool()

    with ask_user_context(call_id="cap-test", agent_name="t", agent_id="t-id"):
        # 1st distinct ask — counted.
        r1 = await tool.ainvoke(
            {"question": "Q1?", "options": _opts(2), "allow_other": True}
        )
        assert "blocked" not in r1.lower()

        # Replay of Q1 — does NOT tick the counter.
        r1_replay = await tool.ainvoke(
            {"question": "Q1?", "options": _opts(2), "allow_other": True}
        )
        assert "blocked" not in r1_replay.lower()

        # 2nd, 3rd distinct asks — counted, still under cap (3).
        for i in range(2, ASK_USER_HARD_CAP + 1):
            r = await tool.ainvoke(
                {"question": f"Q{i}?", "options": _opts(2), "allow_other": True}
            )
            assert "blocked" not in r.lower(), f"ask #{i} should not be blocked"

        # 4th distinct ask exceeds the cap — short-circuits without interrupt.
        n_before = len(captured)
        r_capped = await tool.ainvoke(
            {"question": "Q-OVER?", "options": _opts(2), "allow_other": True}
        )
        assert "blocked" in r_capped.lower()
        # No new interrupt fired for the capped call.
        assert len(captured) == n_before


@pytest.mark.asyncio
async def test_validation_errors_reach_tool_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bad args don't pause the graph — they return a guidance string."""
    monkeypatch.setattr(
        "harness.tools.ask_user.interrupt",
        lambda _payload: {"selected": ["a"]},
    )
    tool = build_ask_user_tool()
    with ask_user_context(call_id="val-test", agent_name="t", agent_id="t-id"):
        out = await tool.ainvoke(
            {"question": "", "options": _opts(2), "allow_other": True}
        )
        assert "error" in out.lower()
        out = await tool.ainvoke(
            {"question": "Q?", "options": _opts(1), "allow_other": True}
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


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _opts(n: int) -> list[dict[str, Any]]:
    return [{"id": f"opt-{i}", "label": f"Opt-{i}"} for i in range(n)]
