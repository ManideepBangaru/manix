"""Smoke tests for the multi-tenancy SQL clause shape + supervisor helpers."""

from __future__ import annotations

from harness.supervisor import (
    _DEP_SPLICE_CAP,
    _list_visible_agents,
    _merge_stage_outputs,
    _splice_dependencies,
)


def test_query_text_includes_owner_subscription_and_public_clauses() -> None:
    # We can't run the SQL without a DB; instead, check the query text shape so
    # a future refactor doesn't accidentally drop a forward-compat clause.
    src = _list_visible_agents.__code__.co_consts
    sql_text = next(
        (c for c in src if isinstance(c, str) and "agent_configs" in c),
        "",
    )
    assert "owner_id = :u" in sql_text
    assert "subscriptions" in sql_text
    assert "visibility = 'public'" in sql_text


# ---------------------------------------------------------------------------
# v1.5 — typed inter-stage data channel
# ---------------------------------------------------------------------------


def test_stage_outputs_inlined_into_dependent_stage() -> None:
    """Stage B's task body must contain stage A's ACTUAL content, not a router paraphrase.

    Pre-v1.5, the router was instructed to inline its expectation of stage A's
    output into stage B's task. Now ``_splice_dependencies`` performs that
    splicing server-side using the real content recorded in ``stage_outputs``.
    """
    task_body = "Plan a workout to match the calories of the upstream recipe."
    completed = {
        0: [
            {
                "agent_name": "recipe-agent",
                "call_id": "abc",
                "content": "Aglio e olio, ~650 kcal per serving.",
            }
        ]
    }
    spliced = _splice_dependencies(task_body, [0], completed)

    assert spliced.startswith(task_body)
    assert "Context from stage 0:" in spliced
    assert "### recipe-agent" in spliced
    assert "Aglio e olio, ~650 kcal per serving." in spliced
    # The original task body must remain intact — splicing is additive.
    assert task_body in spliced


def test_splice_dependencies_handles_empty_stage() -> None:
    spliced = _splice_dependencies("Use the prior output.", [0], {})
    assert "stage 0 produced no output" in spliced


def test_splice_dependencies_concats_parallel_agents_in_one_stage() -> None:
    completed = {
        0: [
            {"agent_name": "agent-a", "call_id": "1", "content": "alpha"},
            {"agent_name": "agent-b", "call_id": "2", "content": "beta"},
        ]
    }
    spliced = _splice_dependencies("Combine.", [0], completed)
    assert "### agent-a" in spliced
    assert "### agent-b" in spliced
    assert "alpha" in spliced
    assert "beta" in spliced


def test_splice_dependencies_truncates_oversized_content() -> None:
    huge = "x" * (_DEP_SPLICE_CAP + 500)
    completed = {0: [{"agent_name": "a", "call_id": "1", "content": huge}]}
    spliced = _splice_dependencies("Use it.", [0], completed)
    assert "[truncated]" in spliced
    # Spliced length must be bounded by the cap + framing — well under raw size.
    assert len(spliced) < _DEP_SPLICE_CAP + 200


def test_merge_stage_outputs_concats_by_stage_index() -> None:
    left = {0: [{"agent_name": "a", "call_id": "1", "content": "x"}]}
    right = {0: [{"agent_name": "b", "call_id": "2", "content": "y"}], 1: [{"call_id": "3"}]}
    out = _merge_stage_outputs(left, right)
    assert len(out[0]) == 2
    assert {e["agent_name"] for e in out[0]} == {"a", "b"}
    assert out[1] == [{"call_id": "3"}]


def test_merge_stage_outputs_handles_none_inputs() -> None:
    assert _merge_stage_outputs(None, None) == {}
    assert _merge_stage_outputs({0: [{"k": 1}]}, None) == {0: [{"k": 1}]}
    assert _merge_stage_outputs(None, {0: [{"k": 1}]}) == {0: [{"k": 1}]}
