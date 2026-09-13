"""Ten /agents/{id}/… sub-resource routes had no ownership check at all.

Skills, MCP servers, builtin tools and the sub-subagent *list* never derived a
user, while their siblings three lines away did it properly — so any agent's MCP
roster was readable and any agent was mutable by id alone.

Driven against a fake connection rather than Postgres so it runs everywhere:
the guard's job is a decision (404 / 403 / proceed), and that decision is what
these pin.
"""

from __future__ import annotations

from typing import Any

import pytest
from starlette.responses import JSONResponse

from harness.control_plane.agents import _require_owned_agent

_AGENT = "11111111-1111-4111-8111-111111111111"


class _FakeResult:
    def __init__(self, row: tuple[Any, ...] | None) -> None:
        self._row = row

    def first(self) -> tuple[Any, ...] | None:
        return self._row


class _FakeConn:
    """Returns one canned row for the owner lookup, and records the query."""

    def __init__(self, row: tuple[Any, ...] | None) -> None:
        self._row = row
        self.executed = 0

    async def execute(self, *_args: Any, **_kw: Any) -> _FakeResult:
        self.executed += 1
        return _FakeResult(self._row)


async def test_proceeds_for_the_owner() -> None:
    conn = _FakeConn(("me",))
    assert await _require_owned_agent(conn, _AGENT, "me") is None


async def test_forbids_another_owner() -> None:
    conn = _FakeConn(("someone-else",))
    resp = await _require_owned_agent(conn, _AGENT, "me")
    assert isinstance(resp, JSONResponse)
    assert resp.status_code == 403


async def test_404s_a_missing_agent() -> None:
    """This is also the 404 `_bump_agent_version_if_exists` was written to
    enable and that no caller ever used — attaching to a nonexistent id used to
    return 200 with nothing written, or 500 on an FK violation."""
    conn = _FakeConn(None)
    resp = await _require_owned_agent(conn, _AGENT, "me")
    assert isinstance(resp, JSONResponse)
    assert resp.status_code == 404


@pytest.mark.parametrize("bad", ["not-a-uuid", "", "../../etc/passwd", "1 OR 1=1"])
async def test_malformed_id_is_404_and_never_reaches_the_database(bad: str) -> None:
    """`{id}` is unvalidated, so a non-UUID used to reach Postgres as
    `invalid input syntax for type uuid` and surface as an unhandled 500."""
    conn = _FakeConn(("me",))
    resp = await _require_owned_agent(conn, bad, "me")
    assert isinstance(resp, JSONResponse)
    assert resp.status_code == 404
    assert conn.executed == 0, "malformed id must short-circuit before the query"


def test_every_sub_resource_route_calls_the_guard() -> None:
    """Pins the set. A new /agents/{id}/… route that forgets the check is the
    exact regression this phase fixed, and it is invisible in review.
    """
    import inspect

    from harness.control_plane import agents as mod

    expected = [
        "list_agent_skills",
        "attach_skill",
        "detach_skill",
        "list_agent_mcps",
        "add_agent_mcp",
        "remove_agent_mcp",
        "list_agent_tools",
        "attach_tool",
        "detach_tool",
        "list_sub_subagents",
    ]
    missing = [
        name
        for name in expected
        if "_require_owned_agent" not in inspect.getsource(getattr(mod, name))
    ]
    assert not missing, f"sub-resource routes missing the ownership guard: {missing}"
