"""Tier 2 semantic store — read + write helpers.

Step 1 ships reads only (`recall_user_facts`) plus a write used by the seed
script. The schema is the locked namespace tuple from §2.1 of the plan:
`(owner_user_id, scope, agent_id, memory_type)`.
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

    def to_jsonable(self) -> dict[str, object]:
        return {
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


async def recall_facts(
    *,
    owner_user_id: str,
    scope: Scope | None = None,
    agent_id: str | None = None,
    memory_type: MemoryType = "semantic",
) -> list[Fact]:
    """Filter by namespace tuple.

    Visibility rules from plan §2.2 are enforced here, not in the tool layer,
    so any future caller (resource, prompt, future REST surface) gets the
    same answer:

      - `scope` omitted → return both global and the requested agent's facts.
      - `scope='global'` → only `(owner, 'global', '*')`.
      - `scope='agent'` → require `agent_id`; return only that agent's facts.
    """
    clauses: list[str] = ["owner_user_id = %s", "memory_type = %s"]
    params: list[object] = [owner_user_id, memory_type]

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
               fact, confidence, source, created_at, updated_at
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
