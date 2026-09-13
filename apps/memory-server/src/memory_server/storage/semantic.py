"""Tier 2 semantic store — read + write helpers.

Step 1 ships reads only (`recall_user_facts`) plus a write used by the seed
script. The schema is the locked namespace tuple from §2.1 of the plan:
`(owner_user_id, scope, agent_id, memory_type)`.

Step 6 adds `superseded_by` (ADR-0006): the extractor never hard-deletes;
contradicting facts get a new row with the loser's `superseded_by` set to
the winner's id. The default `recall_facts` filters `superseded_by IS NULL`
so callers see current truth without opting in. `include_superseded=True`
is the audit/debug escape hatch (used by verify.py and any future admin
surface; never exposed through the MCP tool).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Sequence

from psycopg.rows import dict_row

from ..db import connection

Scope = Literal["global", "agent"]
MemoryType = Literal["semantic", "procedural"]

#: Default ceiling on a recall. Also the ceiling on what the extractor sees as
#: `existing_facts`, so above this many current facts it can no longer supersede
#: the low-confidence tail — it never sees those rows to contradict them.
#: ponytail: one global number, per-caller limits if a surface needs its own.
DEFAULT_RECALL_LIMIT = 50


@dataclass(frozen=True, slots=True)
class Fact:
    id: str
    owner_user_id: str
    scope: Scope
    agent_id: str
    memory_type: MemoryType
    fact: str
    confidence: float | None
    source: str | None
    created_at: datetime
    updated_at: datetime
    # NULL = current truth. The extractor sets this on the older row when
    # a higher-confidence contradiction lands. Plan §5 Step 6 + ADR-0006.
    superseded_by: str | None = None

    def to_jsonable(self) -> dict[str, object]:
        out: dict[str, object] = {
            "id": self.id,
            "scope": self.scope,
            "agent_id": self.agent_id,
            "memory_type": self.memory_type,
            "fact": self.fact,
            "confidence": self.confidence,
            "source": self.source,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }
        # Only emit the field when it carries information; the MCP tool
        # surface stays backward-compatible with pre-Step-6 clients.
        if self.superseded_by is not None:
            out["superseded_by"] = self.superseded_by
        return out


async def recall_facts(
    *,
    owner_user_id: str,
    scope: Scope | None = None,
    agent_id: str | None = None,
    memory_type: MemoryType = "semantic",
    include_superseded: bool = False,
    limit: int = DEFAULT_RECALL_LIMIT,
) -> list[Fact]:
    """Filter by namespace tuple.

    Visibility rules from plan §2.2 are enforced here, not in the tool layer,
    so any future caller (resource, prompt, future REST surface) gets the
    same answer:

      - `scope` omitted → return both global and the requested agent's facts.
      - `scope='global'` → only `(owner, 'global', '*')`.
      - `scope='agent'` → require `agent_id`; return only that agent's facts.

    `include_superseded` is the Step 6 escape hatch (ADR-0006). It defaults
    to False so the MCP tool and the resource path see only current truth.
    Audit callers (verify.py, future admin tools) pass True.

    `limit` bounds the result. This was unbounded while being spliced into
    every chitchat system prompt, so the prompt grew without ceiling as the
    extractor learned. Ordering is by confidence first so the truncation drops
    the least-certain facts rather than an arbitrary slice.
    """
    clauses: list[str] = ["owner_user_id = %s", "memory_type = %s"]
    params: list[object] = [owner_user_id, memory_type]
    if not include_superseded:
        clauses.append("superseded_by IS NULL")

    if scope == "global":
        clauses.append("scope = 'global'")
    elif scope == "agent":
        if not agent_id or agent_id == "*":
            raise ValueError("scope='agent' requires a concrete agent_id (not '*').")
        clauses.append("scope = 'agent'")
        clauses.append("agent_id = %s")
        params.append(agent_id)
    else:
        # No explicit scope: union of global + (optional) agent-specific.
        if agent_id and agent_id != "*":
            clauses.append("(scope = 'global' OR (scope = 'agent' AND agent_id = %s))")
            params.append(agent_id)
        else:
            clauses.append("scope = 'global'")

    sql = f"""
        SELECT id::text, owner_user_id, scope, agent_id, memory_type,
               fact, confidence, source, created_at, updated_at,
               superseded_by::text AS superseded_by
        FROM semantic_facts
        WHERE {' AND '.join(clauses)}
        ORDER BY confidence DESC NULLS LAST, created_at DESC
        LIMIT {int(limit)}
    """

    async with connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql, params)
            rows = await cur.fetchall()
    return [Fact(**row) for row in rows]


async def insert_fact(
    *,
    owner_user_id: str,
    scope: Scope,
    agent_id: str,
    fact: str,
    confidence: float | None = None,
    source: str | None = None,
    memory_type: MemoryType = "semantic",
) -> str:
    """Write a single fact. Used by the seed script.

    The MCP-tool write path (`record_fact`) is Step 2 / Step 6 territory and
    not exposed yet.
    """
    if scope == "global" and agent_id != "*":
        raise ValueError("Global facts must use agent_id='*'.")
    if scope == "agent" and agent_id == "*":
        raise ValueError("Agent-scoped facts require a concrete agent_id.")

    async with connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO semantic_facts
                    (owner_user_id, scope, agent_id, memory_type, fact, confidence, source)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (owner_user_id, scope, agent_id, memory_type, md5(fact))
                    WHERE superseded_by IS NULL
                    DO NOTHING
                RETURNING id::text
                """,
                (owner_user_id, scope, agent_id, memory_type, fact, confidence, source),
            )
            row = await cur.fetchone()
            if row is None:
                # Seeding over a store that already learned the same fact.
                # Return the existing row rather than raising — the seed is
                # meant to be re-runnable.
                await cur.execute(
                    """
                    SELECT id::text FROM semantic_facts
                    WHERE owner_user_id = %s AND scope = %s AND agent_id = %s
                      AND memory_type = %s AND md5(fact) = md5(%s)
                      AND superseded_by IS NULL
                    """,
                    (owner_user_id, scope, agent_id, memory_type, fact),
                )
                row = await cur.fetchone()
                assert row is not None, "conflict without a conflicting row"
            await conn.commit()
            return row[0]


async def write_extraction(
    *,
    owner_user_id: str,
    source: str,
    new_facts: Sequence[tuple[str, float]],
    supersedes: Sequence[tuple[str, int]],
    thread_cursor: tuple[str, str] | None,
) -> tuple[list[str], list[str]]:
    """Insert facts, apply supersedes and advance the cursor — atomically.

    These used to be separate auto-committing calls: `insert_fact` per fact,
    then `mark_superseded` per pair. A fact superseded by someone else between
    the two left BOTH rows with `superseded_by IS NULL`, i.e. two contradictory
    current truths, and there was no way to walk that back. One transaction
    means the pair is never half-written.

    Deliberately dumb: the strictly-higher-confidence adjudication (ADR-0006)
    happens in the extractor before this is called, because it needs nothing
    from the database that the caller has not already loaded. `supersedes`
    carries `(old_fact_id, index into new_facts)` pairs that already won.

    A fact the store already holds as current truth is not re-inserted (the
    partial unique index from migration 005) and does not appear in
    `inserted_ids`, but it still occupies its position for the purposes of
    `supersedes`, resolved to the existing row's id.

    `thread_cursor` is `(thread_id, last_msg_id)`, upserted in the same
    transaction — including when `new_facts` is empty, which is the common
    case and the whole reason migration 004 exists. None for the document
    path, which has no moving cursor.

    Returns `(inserted_ids, superseded_ids)`.
    """
    inserted: list[str] = []
    superseded: list[str] = []
    #: Positions in `inserted` that resolved to a pre-existing row rather than
    #: a new one. Excluded from the reported ids so telemetry doesn't claim
    #: writes that never happened. Tracked by POSITION, not by id: a batch
    #: restating the same new fact twice writes it once and resolves the second
    #: entry to the row just written, and filtering by id would then drop that
    #: id from `inserted_ids` entirely — reporting zero writes for a row that
    #: exists.
    duplicate_positions: set[int] = set()
    async with connection() as conn:
        # An explicit transaction block, not the `conn.commit()` at the end
        # that the rest of this module uses: `commit()` only makes the HAPPY
        # path atomic. If the UPDATE below raises mid-loop, whether the inserts
        # survive is then up to the pool's exit semantics — which is not
        # something to leave implicit in the one function whose entire purpose
        # is that the pair is never half-written. This rolls back on any
        # exception and commits on clean exit.
        async with conn.transaction():
            cur = conn.cursor()
            for text, confidence in new_facts:
                # ON CONFLICT against the partial unique index from migration
                # 005 — the conflict target repeats its predicate because
                # Postgres infers a partial index only when it does.
                await cur.execute(
                    """
                    INSERT INTO semantic_facts
                        (owner_user_id, scope, agent_id, memory_type,
                         fact, confidence, source)
                    VALUES (%s, 'global', '*', 'semantic', %s, %s, %s)
                    ON CONFLICT (owner_user_id, scope, agent_id, memory_type, md5(fact))
                        WHERE superseded_by IS NULL
                        DO NOTHING
                    RETURNING id::text
                    """,
                    (owner_user_id, text, confidence, source),
                )
                row = await cur.fetchone()
                if row is None:
                    # The model restated a fact we already hold. Resolve to the
                    # existing current row rather than dropping the entry:
                    # `supersedes` indexes into this list by position, so a
                    # short list would silently point every later judgment at
                    # the wrong fact.
                    await cur.execute(
                        """
                        SELECT id::text FROM semantic_facts
                        WHERE owner_user_id = %s AND scope = 'global'
                          AND agent_id = '*' AND memory_type = 'semantic'
                          AND md5(fact) = md5(%s) AND superseded_by IS NULL
                        """,
                        (owner_user_id, text),
                    )
                    row = await cur.fetchone()
                    assert row is not None, "conflict without a conflicting row"
                    duplicate_positions.add(len(inserted))
                inserted.append(str(row[0]))

            for old_id, new_index in supersedes:
                winner = inserted[new_index]
                if winner == old_id:
                    # Only reachable via the duplicate path above: the model
                    # restated a fact AND asked to supersede that same fact.
                    # `superseded_by = id` would drop it out of current truth
                    # entirely — the row would supersede itself into oblivion.
                    continue
                await cur.execute(
                    """
                    UPDATE semantic_facts
                    SET superseded_by = %s::uuid, updated_at = now()
                    WHERE id = %s::uuid AND owner_user_id = %s
                    """,
                    (winner, old_id, owner_user_id),
                )
                if cur.rowcount > 0:
                    superseded.append(old_id)

            if thread_cursor is not None:
                thread_id, last_msg_id = thread_cursor
                await cur.execute(
                    """
                    INSERT INTO extraction_cursors
                        (owner_user_id, thread_id, last_msg_id)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (owner_user_id, thread_id)
                    DO UPDATE SET last_msg_id = EXCLUDED.last_msg_id,
                                  updated_at = now()
                    """,
                    (owner_user_id, thread_id, last_msg_id),
                )
    return (
        [i for n, i in enumerate(inserted) if n not in duplicate_positions],
        superseded,
    )


async def get_thread_cursor(*, owner_user_id: str, thread_id: str) -> str | None:
    """The last transcript message id this thread has been extracted through.

    None means "never extracted" — the caller treats the whole transcript as
    new. Replaces `find_last_source_cursor`, which recovered this from
    `semantic_facts.source` with an unescaped `LIKE` and therefore only moved
    when an extraction happened to produce a fact (migration 004).
    """
    async with connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT last_msg_id FROM extraction_cursors
                WHERE owner_user_id = %s AND thread_id = %s
                """,
                (owner_user_id, thread_id),
            )
            row = await cur.fetchone()
            return None if row is None else str(row[0])


async def source_exists(*, owner_user_id: str, source: str) -> bool:
    """Has any fact ever been derived from this exact source?

    The document path's idempotency check: a `doc:<interaction_id>` summary is
    immutable and extracted once, ever, so existence is the right question
    there — unlike a thread, which has a moving cursor. Equality against the
    index added in migration 004, so nothing to escape.
    """
    async with connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT 1 FROM semantic_facts
                WHERE owner_user_id = %s AND source = %s
                LIMIT 1
                """,
                (owner_user_id, source),
            )
            return await cur.fetchone() is not None


async def delete_all_for_owner(owner_user_id: str) -> int:
    """Test/seed helper. Not exposed over MCP."""
    async with connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM semantic_facts WHERE owner_user_id = %s",
                (owner_user_id,),
            )
            await conn.commit()
            return cur.rowcount


def render_profile_block(facts: Sequence[Fact]) -> str:
    """Assemble a prompt-ready block from a list of facts.

    Format is deliberately plain markdown. Clients that auto-attach the
    `memory://user/profile` resource paste it straight into a system prompt.
    """
    if not facts:
        return "# User profile\n\n(no facts on file yet)\n"

    lines = ["# User profile", "", "Facts the user has on file:"]
    for f in facts:
        confidence = f" _(confidence {f.confidence:.2f})_" if f.confidence is not None else ""
        lines.append(f"- {f.fact}{confidence}")
    lines.append("")
    return "\n".join(lines)
