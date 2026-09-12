"""The sidebar thread list must not ship thread state.

``threads.search`` returns every column unless told otherwise — including
``values``, which for this system means each thread's full message history *and*
its cumulative ``activity_log``. At ``limit=200`` that produced an 886 KB
response for a sidebar that renders a title and an id, refetched on load, after
every new thread, and after every title write. It grows with every thread and
every turn.

These pin the field selection so a future edit can't silently reintroduce it.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from starlette.requests import Request

from harness.control_plane import threads as threads_mod


class _RecordingThreads:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.search_kwargs: dict[str, Any] = {}

    async def search(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.search_kwargs = kwargs
        select = kwargs.get("select")
        if not select:
            return self.rows
        return [{k: v for k, v in r.items() if k in select} for r in self.rows]


class _FakeClient:
    def __init__(self, threads: _RecordingThreads) -> None:
        self.threads = threads


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/harness/threads",
            "headers": [(b"x-harness-user", b"me")],
            "query_string": b"",
        }
    )


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> _RecordingThreads:
    """One thread carrying a deliberately huge `values` blob."""
    rows = [
        {
            "thread_id": "t-1",
            "created_at": "2026-08-29T12:00:00Z",
            "updated_at": "2026-08-29T12:01:00Z",
            "metadata": {"owner_id": "me", "title": "Movie night"},
            "status": "idle",
            "values": {
                "messages": [{"type": "ai", "content": "x" * 200_000}],
                "activity_log": [{"kind": "subagent_finished", "content": "y" * 200_000}],
            },
        }
    ]
    fake = _RecordingThreads(rows)
    monkeypatch.setattr(threads_mod, "_client", lambda: _FakeClient(fake))
    return fake


@pytest.mark.asyncio
async def test_list_threads_selects_only_sidebar_fields(
    recorded: _RecordingThreads,
) -> None:
    await threads_mod.list_threads(_request())

    select = recorded.search_kwargs.get("select")
    assert select, "an explicit select is required — the default returns everything"
    assert "values" not in select, "thread state must never reach the sidebar"
    # Exactly what frontend/lib/control-plane.ts::ThreadSummary declares.
    assert set(select) == {"thread_id", "created_at", "updated_at", "metadata"}


@pytest.mark.asyncio
async def test_list_threads_response_stays_small(recorded: _RecordingThreads) -> None:
    """End-to-end on the projection: 400 KB of state must not reach the client."""
    resp = await threads_mod.list_threads(_request())

    body = bytes(resp.body)
    assert len(body) < 2_000, f"sidebar payload ballooned to {len(body):,}B"
    payload = json.loads(body)
    assert payload[0]["metadata"]["title"] == "Movie night"
    assert "values" not in payload[0]


@pytest.mark.asyncio
async def test_owner_filter_still_works_with_the_narrowed_select(
    recorded: _RecordingThreads,
) -> None:
    """`metadata` must stay selected — the owner scoping reads it."""
    recorded.rows.append(
        {
            "thread_id": "t-2",
            "created_at": "2026-08-29T12:00:00Z",
            "updated_at": "2026-08-29T12:01:00Z",
            "metadata": {"owner_id": "someone-else"},
        }
    )

    resp = await threads_mod.list_threads(_request())

    ids = [t["thread_id"] for t in json.loads(bytes(resp.body))]
    assert ids == ["t-1"], "another owner's thread leaked into the list"
