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


def test_memo_is_bounded_and_evicts_oldest_first() -> None:
    """Eviction is safe: thread metadata in Postgres re-derives the value."""
    cap = subagent_dispatch._SNAPSHOT_MEMO_MAX
    for i in range(cap + 10):
        _memoise_snapshot((f"thread-{i}", "agent-1"), i)

    assert len(_snapshotted) == cap
    assert ("thread-0", "agent-1") not in _snapshotted, "oldest should be evicted"
    assert _snapshotted[(f"thread-{cap + 9}", "agent-1")] == cap + 9
