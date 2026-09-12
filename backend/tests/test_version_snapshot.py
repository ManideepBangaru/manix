"""Regressions for the lock-config-per-thread version snapshot.

``_ensure_version_snapshot`` memoises per ``(thread_id, agent_id)`` so it only
writes thread metadata once. The memo used to be a ``set`` and the hit path
returned ``current_version`` — so every dispatch after the first reported
whatever the agent's version is *now*, not the version the thread is locked to,
and skipped the drift check entirely. ``agent.version_drift`` could therefore
never fire more than once per thread per process, which is also the trigger
condition DEFERRED.md names for building strict replay.

These exercise the memo path directly: it returns before touching
``langgraph_runtime``, so no DB or app runtime is needed.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from harness import subagent_dispatch
from harness.subagent_dispatch import (
    _ensure_version_snapshot,
    _memoise_snapshot,
    _snapshotted,
)


class _RecordingLog:
    """Stand-in for the structlog logger that records warning events."""

    def __init__(self) -> None:
        self.warnings: list[tuple[str, dict[str, Any]]] = []

    def warning(self, event: str, **kw: Any) -> None:
        self.warnings.append((event, kw))

    def info(self, event: str, **kw: Any) -> None:  # pragma: no cover - unused
        pass


@pytest.fixture(autouse=True)
def _clean_memo() -> Any:
    _snapshotted.clear()
    yield
    _snapshotted.clear()


@pytest.fixture
def rec_log(monkeypatch: pytest.MonkeyPatch) -> _RecordingLog:
    rec = _RecordingLog()
    monkeypatch.setattr(subagent_dispatch, "log", rec)
    return rec


@pytest.mark.asyncio
async def test_memo_hit_returns_snapshotted_version_not_current() -> None:
    """The locked version wins — this is the actual regression."""
    _memoise_snapshot(("thread-1", "agent-1"), 3)

    got = await _ensure_version_snapshot("thread-1", "agent-1", current_version=7)

    assert got == 3, "must return the version the thread is locked to, not current"


@pytest.mark.asyncio
async def test_memo_hit_still_warns_on_drift(rec_log: _RecordingLog) -> None:
    """Drift must be reported on every dispatch, not only the first."""
    _memoise_snapshot(("thread-1", "agent-1"), 3)

    for _ in range(3):
        await _ensure_version_snapshot("thread-1", "agent-1", current_version=7)

    drift = [kw for event, kw in rec_log.warnings if event == "agent.version_drift"]
    assert len(drift) == 3, "every dispatch under drift should warn"
    assert drift[0]["snapshotted"] == 3
    assert drift[0]["current"] == 7


@pytest.mark.asyncio
async def test_no_drift_warning_when_versions_match(rec_log: _RecordingLog) -> None:
    _memoise_snapshot(("thread-1", "agent-1"), 5)

    got = await _ensure_version_snapshot("thread-1", "agent-1", current_version=5)

    assert got == 5
    assert [e for e, _ in rec_log.warnings if e == "agent.version_drift"] == []


@pytest.mark.asyncio
async def test_memo_is_keyed_per_thread_and_agent() -> None:
    _memoise_snapshot(("thread-1", "agent-1"), 2)
    _memoise_snapshot(("thread-2", "agent-1"), 9)

    assert await _ensure_version_snapshot("thread-1", "agent-1", 99) == 2
    assert await _ensure_version_snapshot("thread-2", "agent-1", 99) == 9


# ---------------------------------------------------------------------------
# The snapshot write itself.
#
# This used to call ``langgraph_runtime.ops.Threads``, which does not exist at
# runtime in the licensed image (the module exports only ``TYPE_CHECKING``), so
# EVERY call fell into the ``except`` and no snapshot was ever written — the
# config-drift banner was permanently dark in production. It now goes through
# the LangGraph SDK client, the same surface the control plane has always used.
# ---------------------------------------------------------------------------


class _FakeThreads:
    def __init__(self, meta: dict[str, Any] | None = None) -> None:
        self.meta: dict[str, Any] = meta if meta is not None else {}
        self.updates: list[dict[str, Any]] = []
        self.get_calls = 0

    async def get(self, thread_id: str) -> dict[str, Any]:
        self.get_calls += 1
        # Read FIRST, then yield — that ordering is the race window. The server
        # reads at request time and the response travels back while a second
        # request is already in flight, so a concurrent caller can be holding a
        # snapshot that is already stale. Reading after the yield would hand
        # back fresh state and the concurrency test below would pass even with
        # the lock removed.
        snapshot = dict(self.meta)
        await asyncio.sleep(0)
        return {"thread_id": thread_id, "metadata": snapshot}

    async def update(self, thread_id: str, metadata: dict[str, Any]) -> None:
        # ``threads.update`` REPLACES metadata wholesale — model that exactly,
        # so a partial write would visibly lose keys.
        self.meta = dict(metadata)
        self.updates.append(dict(metadata))


class _FakeClient:
    def __init__(self, threads: _FakeThreads) -> None:
        self.threads = threads


@pytest.fixture
def fake_threads(monkeypatch: pytest.MonkeyPatch) -> _FakeThreads:
    threads = _FakeThreads({"owner_id": "me", "title": "Movie night"})
    monkeypatch.setattr(
        subagent_dispatch, "lg_client", lambda: _FakeClient(threads)
    )
    return threads


@pytest.mark.asyncio
async def test_first_dispatch_writes_the_snapshot(fake_threads: _FakeThreads) -> None:
    got = await _ensure_version_snapshot("thread-1", "agent-1", current_version=4)

    assert got == 4
    assert fake_threads.meta["agent_versions"] == {"agent-1": 4}
    # Pre-existing metadata must survive the merge.
    assert fake_threads.meta["owner_id"] == "me"
    assert fake_threads.meta["title"] == "Movie night"


@pytest.mark.asyncio
async def test_existing_snapshot_is_read_back_not_overwritten(
    fake_threads: _FakeThreads,
) -> None:
    fake_threads.meta["agent_versions"] = {"agent-1": 2}

    got = await _ensure_version_snapshot("thread-1", "agent-1", current_version=9)

    assert got == 2, "the thread stays locked to the version it snapshotted"
    assert fake_threads.updates == [], "reading a snapshot must not write"


@pytest.mark.asyncio
async def test_concurrent_dispatches_do_not_lose_each_others_entries(
    fake_threads: _FakeThreads,
) -> None:
    """Parallel stages make the read-modify-write race the common case.

    Both subagents snapshot the same thread within a millisecond of each other
    (exactly what the production logs show). Without the per-thread lock, both
    read the old metadata and the second ``update`` clobbers the first agent's
    entry — silently un-tracking one agent for the life of the thread.
    """
    results = await asyncio.gather(
        _ensure_version_snapshot("thread-1", "agent-a", 1),
        _ensure_version_snapshot("thread-1", "agent-b", 7),
    )

    assert sorted(results) == [1, 7]
    assert fake_threads.meta["agent_versions"] == {"agent-a": 1, "agent-b": 7}
    assert fake_threads.meta["owner_id"] == "me"


@pytest.mark.asyncio
async def test_snapshot_failure_is_non_fatal(monkeypatch: pytest.MonkeyPatch) -> None:
    """A snapshot problem must never take down the dispatch."""

    class _Boom:
        @property
        def threads(self) -> Any:
            raise RuntimeError("server unreachable")

    monkeypatch.setattr(subagent_dispatch, "lg_client", lambda: _Boom())

    got = await _ensure_version_snapshot("thread-1", "agent-1", current_version=3)

    assert got == 3, "falls back to the current version rather than raising"
    assert ("thread-1", "agent-1") not in _snapshotted, "a failed write must not memoise"


def test_memo_is_bounded_and_evicts_oldest_first() -> None:
    """Eviction is safe: thread metadata in Postgres re-derives the value."""
    cap = subagent_dispatch._SNAPSHOT_MEMO_MAX
    for i in range(cap + 10):
        _memoise_snapshot((f"thread-{i}", "agent-1"), i)

    assert len(_snapshotted) == cap
    assert ("thread-0", "agent-1") not in _snapshotted, "oldest should be evicted"
    assert _snapshotted[(f"thread-{cap + 9}", "agent-1")] == cap + 9
