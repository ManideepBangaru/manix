"""Migration 004 + the write transaction, against a real Postgres.

Skipped unless `MEMORY_DATABASE_URL` (default: the compose DSN) answers. The
migration and the transaction are the two pieces of this change that cannot be
verified any other way — a DELETE ordering or an ON CONFLICT target is not the
kind of thing a mock tells you about. Run them with `docker compose up postgres
memory-server` and then `uv run --extra dev pytest` in this directory.

Everything here confines itself to a test-only `owner_user_id` and cleans up
after itself, so it is safe against a developer's real memory DB.
"""

from __future__ import annotations

import os
import uuid

import pytest

from memory_server import db
from memory_server.extractor.runner import thread_source
from memory_server.storage import semantic

_URL = os.environ.get(
    "MEMORY_DATABASE_URL", "postgresql://harness:harness@localhost:5432/memory"
)
_OWNER = "pytest-memory-server"


def _skip_reason() -> str | None:
    """None when runnable. Distinguishes "no DB" from "stale schema" — the two
    need different fixes and conflating them sends people chasing the wrong one.
    """
    import psycopg

    try:
        conn = psycopg.connect(_URL, connect_timeout=2)
    except Exception as exc:
        return f"memory DB unreachable at {_URL}: {type(exc).__name__}"
    with conn:
        try:
            conn.execute("SELECT 1 FROM extraction_cursors LIMIT 1")
        except Exception:
            return "migration 004 not applied — run memory-server-migrate"
        found = conn.execute(
            "SELECT 1 FROM pg_indexes WHERE indexname = 'semantic_facts_current_fact_uq'"
        ).fetchone()
        if found is None:
            return "migration 005 not applied — run memory-server-migrate"
    return None


requires_db = pytest.mark.skipif(_skip_reason() is not None, reason=_skip_reason() or "")


@pytest.fixture
async def pool() -> object:
    await db.init_pool(_URL)
    try:
        yield None
    finally:
        async with db.connection() as conn:
            await conn.execute(
                "DELETE FROM semantic_facts WHERE owner_user_id = %s", (_OWNER,)
            )
            await conn.execute(
                "DELETE FROM extraction_cursors WHERE owner_user_id = %s", (_OWNER,)
            )
            await conn.commit()
        await db.close_pool()


@requires_db
async def test_zero_fact_apply_advances_the_cursor(pool: object) -> None:
    thread_id = f"t-{uuid.uuid4().hex}"
    assert await semantic.get_thread_cursor(owner_user_id=_OWNER, thread_id=thread_id) is None

    inserted, superseded = await semantic.write_extraction(
        owner_user_id=_OWNER,
        source=thread_source(thread_id, "m-1"),
        new_facts=[],
        supersedes=[],
        thread_cursor=(thread_id, "m-1"),
    )
    assert (inserted, superseded) == ([], [])
    assert await semantic.get_thread_cursor(
        owner_user_id=_OWNER, thread_id=thread_id
    ) == "m-1"

    # Upsert, not insert — a second apply on the same thread moves it.
    await semantic.write_extraction(
        owner_user_id=_OWNER,
        source=thread_source(thread_id, "m-4"),
        new_facts=[],
        supersedes=[],
        thread_cursor=(thread_id, "m-4"),
    )
    assert await semantic.get_thread_cursor(
        owner_user_id=_OWNER, thread_id=thread_id
    ) == "m-4"


@requires_db
async def test_insert_and_supersede_land_together(pool: object) -> None:
    """The pair used to be two auto-committing calls, so a crash between them
    left both rows with `superseded_by IS NULL` — two contradictory truths."""
    thread_id = f"t-{uuid.uuid4().hex}"
    old_id = await semantic.insert_fact(
        owner_user_id=_OWNER,
        scope="global",
        agent_id="*",
        fact="likes sci-fi",
        confidence=0.6,
        source=thread_source(thread_id, "m-0"),
    )

    inserted, superseded = await semantic.write_extraction(
        owner_user_id=_OWNER,
        source=thread_source(thread_id, "m-2"),
        new_facts=[("dislikes sci-fi", 0.9)],
        supersedes=[(old_id, 0)],
        thread_cursor=(thread_id, "m-2"),
    )
    assert len(inserted) == 1
    assert superseded == [old_id]

    current = await semantic.recall_facts(owner_user_id=_OWNER, scope="global")
    assert [f.fact for f in current] == ["dislikes sci-fi"]

    everything = await semantic.recall_facts(
        owner_user_id=_OWNER, scope="global", include_superseded=True
    )
    old = next(f for f in everything if f.id == old_id)
    assert old.superseded_by == inserted[0]


@requires_db
async def test_source_exists_is_an_equality_check(pool: object) -> None:
    await semantic.insert_fact(
        owner_user_id=_OWNER,
        scope="global",
        agent_id="*",
        fact="from a document",
        confidence=0.7,
        source="doc:abc",
    )
    assert await semantic.source_exists(owner_user_id=_OWNER, source="doc:abc")
    # `_` is a LIKE wildcard; the helper this replaced would have matched here.
    assert not await semantic.source_exists(owner_user_id=_OWNER, source="doc:a_c")


@requires_db
async def test_recall_is_bounded_and_confidence_ranked(pool: object) -> None:
    for i in range(5):
        await semantic.insert_fact(
            owner_user_id=_OWNER,
            scope="global",
            agent_id="*",
            fact=f"fact {i}",
            confidence=0.1 * (i + 1),
            source=f"doc:seed-{i}",
        )
    top = await semantic.recall_facts(owner_user_id=_OWNER, scope="global", limit=2)
    assert [f.fact for f in top] == ["fact 4", "fact 3"]


@requires_db
async def test_a_restated_fact_is_not_duplicated(pool: object) -> None:
    """Migration 005's partial unique index, exercised through the write path."""
    thread_id = f"t-{uuid.uuid4().hex}"
    first, _ = await semantic.write_extraction(
        owner_user_id=_OWNER,
        source=thread_source(thread_id, "m-1"),
        new_facts=[("likes long walks", 0.7)],
        supersedes=[],
        thread_cursor=(thread_id, "m-1"),
    )
    again, _ = await semantic.write_extraction(
        owner_user_id=_OWNER,
        source=thread_source(thread_id, "m-2"),
        new_facts=[("likes long walks", 0.9)],
        supersedes=[],
        thread_cursor=(thread_id, "m-2"),
    )
    # Reported as written once, stored once.
    assert len(first) == 1 and again == []
    current = await semantic.recall_facts(owner_user_id=_OWNER, scope="global")
    assert [f.fact for f in current] == ["likes long walks"]


@requires_db
async def test_a_reasserted_preference_still_lands(pool: object) -> None:
    """The index is partial ON PURPOSE.

    like → dislike → like again is a legitimate sequence, and the third
    assertion's tuple matches the first's. A full-history unique constraint
    would silently drop it and leave the store holding the opposite of what
    the user last said.
    """
    thread_id = f"t-{uuid.uuid4().hex}"
    liked, _ = await semantic.write_extraction(
        owner_user_id=_OWNER, source=thread_source(thread_id, "m-1"),
        new_facts=[("enjoys sci-fi", 0.6)], supersedes=[],
        thread_cursor=(thread_id, "m-1"),
    )
    disliked, _ = await semantic.write_extraction(
        owner_user_id=_OWNER, source=thread_source(thread_id, "m-2"),
        new_facts=[("does not enjoy sci-fi", 0.8)], supersedes=[(liked[0], 0)],
        thread_cursor=(thread_id, "m-2"),
    )
    relike, _ = await semantic.write_extraction(
        owner_user_id=_OWNER, source=thread_source(thread_id, "m-3"),
        new_facts=[("enjoys sci-fi", 0.9)], supersedes=[(disliked[0], 0)],
        thread_cursor=(thread_id, "m-3"),
    )
    assert len(relike) == 1, "the re-assertion must be insertable"
    current = await semantic.recall_facts(owner_user_id=_OWNER, scope="global")
    assert [f.fact for f in current] == ["enjoys sci-fi"]
    assert current[0].confidence == 0.9


@requires_db
async def test_a_restated_fact_never_supersedes_itself(pool: object) -> None:
    """A model can restate a fact AND ask to supersede that same fact.

    Resolving the duplicate to the existing row makes winner == loser, and
    `superseded_by = id` would drop the row out of current truth entirely.
    """
    thread_id = f"t-{uuid.uuid4().hex}"
    ids, _ = await semantic.write_extraction(
        owner_user_id=_OWNER, source=thread_source(thread_id, "m-1"),
        new_facts=[("is vegetarian", 0.7)], supersedes=[],
        thread_cursor=(thread_id, "m-1"),
    )
    await semantic.write_extraction(
        owner_user_id=_OWNER, source=thread_source(thread_id, "m-2"),
        new_facts=[("is vegetarian", 0.9)], supersedes=[(ids[0], 0)],
        thread_cursor=(thread_id, "m-2"),
    )
    current = await semantic.recall_facts(owner_user_id=_OWNER, scope="global")
    assert [f.fact for f in current] == ["is vegetarian"], "the fact vanished"


@requires_db
async def test_the_same_new_fact_twice_in_one_batch(pool: object) -> None:
    """The second entry conflicts with the row the FIRST entry just wrote.

    Tracking duplicates by row id rather than by position meant that id was
    then filtered out of `inserted_ids` — reporting zero writes for a row that
    demonstrably exists.
    """
    thread_id = f"t-{uuid.uuid4().hex}"
    inserted, _ = await semantic.write_extraction(
        owner_user_id=_OWNER,
        source=thread_source(thread_id, "m-1"),
        new_facts=[("drinks oat milk", 0.5), ("drinks oat milk", 0.9)],
        supersedes=[],
        thread_cursor=(thread_id, "m-1"),
    )
    current = await semantic.recall_facts(owner_user_id=_OWNER, scope="global")
    assert [f.fact for f in current] == ["drinks oat milk"]
    assert inserted == [current[0].id], "the write happened; report it once"
