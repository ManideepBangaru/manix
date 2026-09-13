"""Tier 3 episodic store — document interactions only (plan §3.1).

Every fact in here is anchored to a single concrete event (a document the
user dropped into a chat) plus an optional user reaction. The generic
`record_event` / `search_episodic` surface is intentionally deferred until
a second event type emerges.

Visibility rules from plan §2.2 are enforced here, not at the tool layer:

  - Episodic events are never auto-loaded — clients query on demand.
  - Owner is always derived from the auth context; never a tool argument.
  - Reads filter on `owner_user_id` first; an agent-scoped recall additionally
    filters on `agent_id`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Sequence

from psycopg.rows import dict_row

from ..db import connection

Feedback = Literal["like", "dislike", "neutral"]

#: Rows kept per (owner, agent). The store had no retention at all, so it grew
#: without bound — and every row carries a 1536-dim embedding, which is the
#: expensive part. Trimmed at write time rather than by a sweeper: there is no
#: scheduler in this process and adding one for this is not worth a container.
#: ponytail: fixed count, switch to age- or size-based if the shape changes.
EPISODIC_RETENTION_PER_AGENT = 500


@dataclass(frozen=True, slots=True)
class DocInteraction:
    id: str
    owner_user_id: str
    agent_id: str
    thread_id: str | None
    doc_ref: str | None
    doc_summary: str
    feedback: Feedback | None
    context_tags: list[str]
    created_at: datetime
    updated_at: datetime
    # Cosine *distance* (0 = identical, 2 = opposite) returned by similarity
    # search. None for non-similarity reads. We expose distance rather than
    # similarity so the ordering matches the SQL (ASC = best match first).
    distance: float | None = None

    def to_jsonable(self) -> dict[str, object]:
        out: dict[str, object] = {
            "id": self.id,
            "agent_id": self.agent_id,
            "thread_id": self.thread_id,
            "doc_ref": self.doc_ref,
            "doc_summary": self.doc_summary,
            "feedback": self.feedback,
            "context_tags": self.context_tags,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
        }
        if self.distance is not None:
            out["distance"] = self.distance
        return out


def _row_to_doc(row: dict[str, object], *, distance: float | None = None) -> DocInteraction:
    # context_tags comes back as a list[str] thanks to psycopg's default
    # array adapter; embedding is stripped at SELECT time so we don't pay to
    # ship 1536 floats to every caller.
    return DocInteraction(
        id=str(row["id"]),
        owner_user_id=str(row["owner_user_id"]),
        agent_id=str(row["agent_id"]),
        thread_id=row["thread_id"] if row["thread_id"] is None else str(row["thread_id"]),
        doc_ref=row["doc_ref"] if row["doc_ref"] is None else str(row["doc_ref"]),
        doc_summary=str(row["doc_summary"]),
        feedback=row["feedback"],  # type: ignore[arg-type]
        context_tags=list(row["context_tags"]) if row["context_tags"] is not None else [],
        created_at=row["created_at"],  # type: ignore[arg-type]
        updated_at=row["updated_at"],  # type: ignore[arg-type]
        distance=distance,
    )


async def insert_doc_interaction(
    *,
    owner_user_id: str,
    agent_id: str,
    doc_summary: str,
    embedding: Sequence[float],
    thread_id: str | None = None,
    doc_ref: str | None = None,
    context_tags: Sequence[str] | None = None,
) -> str:
    """Write a new interaction. `feedback` stays NULL until the user reacts."""
    if not doc_summary.strip():
        raise ValueError("doc_summary cannot be empty.")
    if not agent_id:
        # The schema enforces NOT NULL; we surface a friendlier error here.
        # Plan §4.2: agent_id is required so per-agent recall isolation
        # actually works (a 'global' bucket would let movie-recco answers
        # leak into fitness-coach context).
        raise ValueError("agent_id is required (no implicit 'global' bucket).")

    # pgvector's psycopg adapter accepts a plain list[float] (or numpy
    # array); we stick with list[float] so the module doesn't drag in numpy.
    vec = list(embedding)

    async with connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO document_interactions (
                    owner_user_id, agent_id, thread_id, doc_ref,
                    doc_summary, context_tags, embedding
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id::text
                """,
                (
                    owner_user_id,
                    agent_id,
                    thread_id,
                    doc_ref,
                    doc_summary,
                    list(context_tags) if context_tags else [],
                    vec,
                ),
            )
            row = await cur.fetchone()
            assert row is not None

            # Same transaction as the insert, so the store can never sit above
            # the ceiling even briefly. `IN (SELECT ... OFFSET)` rather than a
            # window function: the index on (owner, agent, created_at DESC)
            # makes the offset scan cheap at these sizes.
            await cur.execute(
                """
                DELETE FROM document_interactions
                WHERE id IN (
                    SELECT id FROM document_interactions
                    WHERE owner_user_id = %s AND agent_id = %s
                    ORDER BY created_at DESC
                    OFFSET %s
                )
                """,
                (owner_user_id, agent_id, EPISODIC_RETENTION_PER_AGENT),
            )
            await conn.commit()
            return row[0]


async def update_feedback(
    *,
    owner_user_id: str,
    interaction_id: str,
    feedback: Feedback,
) -> bool:
    """Set the user's reaction on a prior interaction.

    Returns True if a row was updated, False if the id didn't match (either
    unknown or owned by a different user — both surface as the same negative
    so a client can't probe for other users' ids).
    """
    if feedback not in ("like", "dislike", "neutral"):
        raise ValueError(f"Unknown feedback value {feedback!r}.")

    async with connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                UPDATE document_interactions
                SET feedback = %s,
                    updated_at = now()
                WHERE id = %s AND owner_user_id = %s
                """,
                (feedback, interaction_id, owner_user_id),
            )
            await conn.commit()
            return cur.rowcount > 0


async def recall_recent(
    *,
    owner_user_id: str,
    agent_id: str | None = None,
    k: int = 10,
) -> list[DocInteraction]:
    """Most-recent N interactions, newest first.

    `agent_id` omitted → all the user's interactions across agents. Useful
    for cross-agent recall ("what did I read recently?"); the per-agent
    filter is the common case the harness uses.
    """
    k = max(1, min(k, 100))
    clauses = ["owner_user_id = %s"]
    params: list[object] = [owner_user_id]
    if agent_id:
        clauses.append("agent_id = %s")
        params.append(agent_id)
    params.append(k)

    sql = f"""
        SELECT id, owner_user_id, agent_id, thread_id, doc_ref,
               doc_summary, feedback, context_tags, created_at, updated_at
        FROM document_interactions
        WHERE {' AND '.join(clauses)}
        ORDER BY created_at DESC
        LIMIT %s
    """

    async with connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql, params)
            rows = await cur.fetchall()
    return [_row_to_doc(r) for r in rows]


async def recall_similar(
    *,
    owner_user_id: str,
    query_embedding: Sequence[float],
    agent_id: str | None = None,
    k: int = 5,
) -> list[DocInteraction]:
    """Approximate cosine-nearest interactions.

    Uses the ivfflat index on (embedding vector_cosine_ops). `<=>` is
    pgvector's cosine-distance operator (0 = identical, 2 = opposite); we
    expose the distance on the result so callers can threshold or display.
    """
    k = max(1, min(k, 50))
    query_vec = list(query_embedding)

    # Placeholder order matches source order in the SQL below:
    #   1. SELECT `embedding <=> %s AS distance`  → query_vec
    #   2. WHERE  owner_user_id = %s              → owner_user_id
    #   3. (opt) WHERE agent_id = %s              → agent_id
    #   4. ORDER BY embedding <=> %s              → query_vec (again)
    #   5. LIMIT %s                                → k
    # psycopg binds positionally, so getting this wrong gives the cryptic
    # "operator does not exist: text = double precision[]" error.
    where_clauses = ["owner_user_id = %s"]
    params: list[object] = [query_vec, owner_user_id]
    if agent_id:
        where_clauses.append("agent_id = %s")
        params.append(agent_id)
    params.append(query_vec)
    params.append(k)

    # Explicit `::vector` casts: psycopg's default array dumper would bind
    # a list[float] as `double precision[]`, which has no `<=>` operator
    # against `vector`. The column dump path doesn't help here because the
    # placeholders aren't tied to a column. Casting on the SQL side keeps
    # us on list[float] (no numpy hard-dep at the call site).
    sql = f"""
        SELECT id, owner_user_id, agent_id, thread_id, doc_ref,
               doc_summary, feedback, context_tags, created_at, updated_at,
               embedding <=> %s::vector AS distance
        FROM document_interactions
        WHERE {' AND '.join(where_clauses)}
        ORDER BY embedding <=> %s::vector ASC
        LIMIT %s
    """

    async with connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql, params)
            rows = await cur.fetchall()

    return [
        _row_to_doc(
            {k_: v for k_, v in r.items() if k_ != "distance"},
            distance=float(r["distance"]),
        )
        for r in rows
    ]


async def delete_all_for_owner(owner_user_id: str) -> int:
    """Test helper — not exposed over MCP."""
    async with connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM document_interactions WHERE owner_user_id = %s",
                (owner_user_id,),
            )
            await conn.commit()
            return cur.rowcount
