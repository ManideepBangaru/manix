"""Smoke tests for the multi-tenancy SQL clause shape."""

from __future__ import annotations

from harness.supervisor import _list_visible_agents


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
