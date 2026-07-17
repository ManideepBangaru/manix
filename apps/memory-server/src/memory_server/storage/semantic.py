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
        ORDER BY created_at ASC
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
                RETURNING id::text
                """,
                (owner_user_id, scope, agent_id, memory_type, fact, confidence, source),
            )
            row = await cur.fetchone()
            assert row is not None
            await conn.commit()
            return row[0]


async def mark_superseded(
    *,
    owner_user_id: str,
    loser_id: str,
    winner_id: str,
) -> bool:
    """Point an older fact at its replacement.

    Idempotent at the row level — re-running with the same loser flips its
    pointer to the latest winner without erroring. Restricted to rows owned
    by `owner_user_id` so a future multi-tenant caller can't cross owners.
    Returns True when a row was patched.

    The extractor calls this; no MCP tool surface (ADR-0006: clients see
    current truth only).
    """
    async with connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                UPDATE semantic_facts
                SET superseded_by = %s::uuid,
                    updated_at = now()
                WHERE id = %s::uuid AND owner_user_id = %s
                """,
                (winner_id, loser_id, owner_user_id),
            )
            await conn.commit()
            return cur.rowcount > 0


async def find_last_source_cursor(
    *,
    owner_user_id: str,
    source_prefix: str,
) -> str | None:
    """Return the most-recent `source` value starting with `source_prefix`.

    The extractor uses this to find its high-water mark before extracting
    from a new transcript slice. For `source_prefix='thread:<tid>:'` we
    return the row with the largest `created_at`, which corresponds to the
    last `up_to_msg` cursor we wrote for that thread (the cursor is
    monotonic within a thread).

    Returns None if no row exists for that prefix — extractor treats that
    as "start from message 0" (extract everything).
    """
    async with connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT source FROM semantic_facts
                WHERE owner_user_id = %s
                  AND source LIKE %s
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (owner_user_id, f"{source_prefix}%"),
            )
            row = await cur.fetchone()
            return None if row is None else str(row[0])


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
