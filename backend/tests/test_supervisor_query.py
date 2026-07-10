"""Smoke tests for the multi-tenancy SQL clause shape + supervisor helpers."""

from __future__ import annotations

from harness.router_prompt import build_router_system_prompt
from harness.supervisor import (
    _DEP_SPLICE_CAP,
    _list_visible_agents,
    _merge_stage_outputs,
    _reset_or_extend,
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


def test_router_catalog_renders_routing_profile() -> None:
    prompt = build_router_system_prompt(
        "{registry}",
        "",
        [
            (
                "fitness-agent",
                "Plans workouts",
                {
                    "use_when": "the user asks for training",
                    "avoid_when": "medical diagnosis",
                    "examples": ["plan a 5k", "build a strength routine"],
                },
            )
        ],
    )
    assert "use when: the user asks for training" in prompt
    assert "avoid when: medical diagnosis" in prompt
    assert "plan a 5k" in prompt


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
    # NEW SEMANTIC: ``right is None`` is the per-turn reset signal, not a
    # no-op. ``router_node`` returns None on every new turn to drop the
    # prior turn's outputs before the next stage_runner fan-out.
    assert _merge_stage_outputs({0: [{"k": 1}]}, None) == {}
    assert _merge_stage_outputs(None, {0: [{"k": 1}]}) == {0: [{"k": 1}]}


# ---------------------------------------------------------------------------
# Per-turn reset reducers (bug-fix for "turn-2 bubble carries turn-1 text").
# ---------------------------------------------------------------------------


def test_reset_or_extend_appends_when_right_is_list() -> None:
    assert _reset_or_extend(None, [{"a": 1}]) == [{"a": 1}]
    assert _reset_or_extend([{"a": 1}], [{"b": 2}]) == [{"a": 1}, {"b": 2}]
    assert _reset_or_extend([{"a": 1}], []) == [{"a": 1}]


def test_reset_or_extend_resets_when_right_is_none() -> None:
    # router_node returns None to clear per-turn working state at the start
    # of every supervisor turn. Without this, ``stage_results`` would carry
    # the prior turn's subagent result into emit_final and produce a
    # concatenated AIMessage.
    assert _reset_or_extend([{"a": 1}, {"b": 2}], None) == []
    assert _reset_or_extend(None, None) == []


def test_stage_results_two_turn_reset_simulation() -> None:
    # Simulate what LangGraph does across two supervisor turns with our
    # reducer: turn 1 lands a result, persists in checkpoint, turn 2's
    # router_node returns None as the first update.
    state: list[dict[str, str]] = []
    # turn 1 — run_subagent_node return
    state = _reset_or_extend(state, [{"content": "turn1"}])
    assert state == [{"content": "turn1"}]
    # turn 2 — router_node return (reset)
    state = _reset_or_extend(state, None)
    assert state == []
    # turn 2 — run_subagent_node return
    state = _reset_or_extend(state, [{"content": "turn2"}])
    # emit_final_node now sees only turn 2's result — the bug fix.
    assert state == [{"content": "turn2"}]


def test_stage_outputs_two_turn_reset_simulation() -> None:
    state: dict[int, list[dict[str, str]]] = {}
    state = _merge_stage_outputs(state, {0: [{"content": "turn1"}]})
    assert state == {0: [{"content": "turn1"}]}
    state = _merge_stage_outputs(state, None)  # router reset
    assert state == {}
    state = _merge_stage_outputs(state, {0: [{"content": "turn2"}]})
    assert state == {0: [{"content": "turn2"}]}
