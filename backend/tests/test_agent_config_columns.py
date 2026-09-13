"""The read path must see every column the compile path reads.

`_load_agent_full` uses an explicit column list rather than `SELECT *`. That is
fine until someone adds a column — because the failure is silent: the key is
simply absent from the config dict, `cfg.get(...)` returns None, and the feature
is quietly off with no error anywhere.

That is exactly what happened to `reasoning_enabled` on the day it shipped. The
migration ran, the API stored the flag, the agent form showed it on, the panel
was wired to render it — and `_apply_reasoning` was never called, because the
loader did not select the column.
"""

from __future__ import annotations

from harness.subagent_factory import _AGENT_COLUMNS


def test_agent_columns_cover_what_compile_reads() -> None:
    for column in (
        "id::text",
        "owner_id",
        "name",
        "description",
        "provider",
        "model",
        "model_params",
        "system_prompt",
        "require_tool_approval",
        "ask_user_enabled",
        "reasoning_enabled",
        "reasoning_budget",
        "version",
    ):
        assert column in _AGENT_COLUMNS, (
            f"{column} is read from the config dict but not selected — "
            "the feature will be silently off"
        )


def test_reasoning_columns_are_not_forgotten_again() -> None:
    """Named separately because this is the one that actually broke."""
    assert "reasoning_enabled" in _AGENT_COLUMNS
    assert "reasoning_budget" in _AGENT_COLUMNS
