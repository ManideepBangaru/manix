"""Extractor source parsing + apply adjudication — the parts with no DB in them.

These are the two places a bug is silent rather than loud. `parse_source` is
the validation on an MCP tool surface that previously accepted any string, and
`_apply_payload`'s index remap decides which new fact supersedes which old one
— get it wrong and the store ends up confidently holding the opposite of what
the user said, with no error anywhere.

The DB-backed halves (`write_extraction`'s transaction, the cursor upsert) are
in test_storage.py and skip without Postgres.
"""

from __future__ import annotations

from typing import Any

import pytest

from memory_server.extractor import runner
from memory_server.extractor.runner import parse_source, thread_source


class _Fact:
    """Minimal stand-in for storage.semantic.Fact — only two fields are read."""

    def __init__(self, fact_id: str, confidence: float | None) -> None:
        self.id = fact_id
        self.confidence = confidence


# ---------------------------------------------------------------------------
# parse_source
# ---------------------------------------------------------------------------


def test_thread_source_round_trips() -> None:
    parsed = parse_source(thread_source("t-1", "m-9"))
    assert parsed is not None
    assert (parsed.kind, parsed.thread_id, parsed.last_msg_id) == ("thread", "t-1", "m-9")


def test_underscores_in_a_thread_id_are_just_characters() -> None:
    """The helper this replaced matched with an unescaped `LIKE`, where `_` is a
    single-character wildcard — so `thread:a_c:` also matched `thread:abc:`.
    Thread ids are UUIDs today, which is the only reason it never bit."""
    parsed = parse_source(thread_source("a_c_d", "m-1"))
    assert parsed is not None
    assert parsed.thread_id == "a_c_d"


def test_a_thread_id_containing_the_separator_keeps_its_tail() -> None:
    """rpartition, not partition: the message id is the tail by construction."""
    parsed = parse_source("thread:weird:up_to_msg:inner:up_to_msg:m-2")
    assert parsed is not None
    assert parsed.thread_id == "weird:up_to_msg:inner"
    assert parsed.last_msg_id == "m-2"


def test_doc_source() -> None:
    parsed = parse_source("doc:interaction-7")
    assert parsed is not None and parsed.kind == "doc"


@pytest.mark.parametrize(
    "source",
    [
        "",
        "nonsense",
        "doc:",
        "thread:",
        "thread:t-1",  # no cursor marker at all
        "thread::up_to_msg:m-1",  # empty thread id
        "thread:t-1:up_to_msg:",  # empty message id
    ],
)
def test_malformed_sources_are_rejected(source: str) -> None:
    assert parse_source(source) is None


# ---------------------------------------------------------------------------
# _apply_payload
# ---------------------------------------------------------------------------


@pytest.fixture
def captured(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Swap the storage write for a spy — everything under test is pure."""
    seen: dict[str, Any] = {}

    async def _write(**kw: Any) -> tuple[list[str], list[str]]:
        seen.update(kw)
        ids = [f"new-{i}" for i in range(len(kw["new_facts"]))]
        return ids, [old for old, _ in kw["supersedes"]]

    monkeypatch.setattr(runner.semantic, "write_extraction", _write)
    return seen


async def test_a_rejected_fact_does_not_shift_the_supersede_target(
    captured: dict[str, Any],
) -> None:
    """The model indexes `supersedes` into ITS list, which contains entries we
    drop. Without a remap, dropping entry 0 makes `new_fact_index: 1` point at
    the wrong fact — and the wrong fact silently replaces a real preference.
    """
    payload = {
        "new_facts": [
            {"fact": "", "confidence": 0.9},  # rejected: empty
            {"fact": "likes sci-fi", "confidence": 0.9},
        ],
        "supersedes": [{"old_fact_id": "old-1", "new_fact_index": 1}],
    }
    result = await runner._apply_payload(
        owner_user_id="me",
        source=thread_source("t-1", "m-3"),
        parsed=parse_source(thread_source("t-1", "m-3")),  # type: ignore[arg-type]
        existing_facts=[_Fact("old-1", 0.5)],
        payload=payload,
    )

    assert captured["new_facts"] == [("likes sci-fi", 0.9)]
    assert captured["supersedes"] == [("old-1", 0)]
    assert result.superseded_ids == ["old-1"]


async def test_equal_confidence_does_not_supersede(captured: dict[str, Any]) -> None:
    """ADR-0006: strictly greater. The server decides, not the model."""
    payload = {
        "new_facts": [{"fact": "dislikes sci-fi", "confidence": 0.8}],
        "supersedes": [{"old_fact_id": "old-1", "new_fact_index": 0}],
    }
    await runner._apply_payload(
        owner_user_id="me",
        source=thread_source("t-1", "m-3"),
        parsed=parse_source(thread_source("t-1", "m-3")),  # type: ignore[arg-type]
        existing_facts=[_Fact("old-1", 0.8)],
        payload=payload,
    )
    assert captured["supersedes"] == []
    assert captured["new_facts"] == [("dislikes sci-fi", 0.8)]


async def test_zero_facts_still_advances_the_cursor(captured: dict[str, Any]) -> None:
    """The entire reason migration 004 exists. The extractor's own prompt says
    an empty result is the common outcome; the cursor used to move only as a
    side effect of inserting a row, so the same slice was re-sent every turn."""
    await runner._apply_payload(
        owner_user_id="me",
        source=thread_source("t-1", "m-7"),
        parsed=parse_source(thread_source("t-1", "m-7")),  # type: ignore[arg-type]
        existing_facts=[],
        payload={"new_facts": [], "supersedes": []},
    )
    assert captured["new_facts"] == []
    assert captured["thread_cursor"] == ("t-1", "m-7")


async def test_the_document_path_carries_no_cursor(captured: dict[str, Any]) -> None:
    """A document summary is immutable and extracted once — there is nothing to
    advance. Idempotency there is an existence check on `source` instead."""
    await runner._apply_payload(
        owner_user_id="me",
        source="doc:i-1",
        parsed=parse_source("doc:i-1"),  # type: ignore[arg-type]
        existing_facts=[],
        payload={"new_facts": [{"fact": "x", "confidence": 0.6}], "supersedes": []},
    )
    assert captured["thread_cursor"] is None
