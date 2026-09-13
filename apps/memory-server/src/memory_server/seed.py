"""Seed the semantic store with 5–10 user-global facts.

Idempotent: re-running clears prior seed-sourced rows for the owner before
re-inserting. Hand-edit the SEED list to add or change facts; the seed
script is the v1 substitute for the Step 6 extractor.
"""

from __future__ import annotations

import asyncio
import sys

import structlog

from .config import load_settings
from .db import close_pool, connection, init_pool
from .storage import semantic

log = structlog.get_logger()

# Confidences are scaled so the top of the ladder sits BELOW what the extractor
# can produce. The prompts cap the model at 0.95 and supersession requires
# strictly greater, so a seeded fact at 0.95 was immortal — a fresh install
# shipped fabricated preferences that outranked anything the user actually
# said, permanently. The relative ordering is deliberate and preserved
# (0.95/0.9/0.85 → 0.8/0.75/0.7); only the ceiling moved.
#
# Source: CLAUDE.md owner preferences + CONTEXT.md project posture. These are
# things the user has stated explicitly in the repo and that any assistant
# attaching memory://user/profile should know cold.
SEED: list[dict[str, object]] = [
    {
        "fact": (
            "Prefers Python for backend work, with Rust and Go as secondary "
            "options. TypeScript / Next.js App Router for frontend."
        ),
        "confidence": 0.8,
    },
    {
        "fact": (
            "Manages Python dependencies exclusively with `uv` (never bare "
            "`pip`) and Node deps with `pnpm`."
        ),
        "confidence": 0.8,
    },
    {
        "fact": (
            "Default LLM stack is the LangChain ecosystem — langchain, "
            "langgraph, langsmith, deepagents. Picking anything else requires "
            "explicit justification."
        ),
        "confidence": 0.75,
    },
    {
        "fact": (
            "Designs systems before writing code. Expects What / Why / How "
            "structured docs with Mermaid diagrams for non-trivial systems."
        ),
        "confidence": 0.75,
    },
    {
        "fact": (
            "Wants full, runnable files in deliverables — no partial diffs, "
            "no 'fill in this section' stubs."
        ),
        "confidence": 0.75,
    },
    {
        "fact": (
            "Currently building a self-hosted Personal Agent Harness "
            "(LangGraph supervisor + deepagent subagents) in solo mode with "
            "a multi-tenant-ready schema."
        ),
        "confidence": 0.75,
    },
    {
        "fact": (
            "Architecturally ruthless about process count: prefers fewer "
            "moving parts, defers Redis / job queues / extra workers until "
            "concrete load demands them (see ADR-0004)."
        ),
        "confidence": 0.7,
    },
    {
        "fact": (
            "Wants long-term memory to outlive any single LLM client — the "
            "memory layer is a standalone MCP server, not embedded in any "
            "one harness (see ADR-0001)."
        ),
        "confidence": 0.8,
    },
]

SEED_SOURCE = "seed_script:v0.1.0"


async def _insert_seed(owner_user_id: str) -> int:
    """Apply the SEED list. Clears prior seed-sourced rows first (so editing
    SEED + re-running is a clean refresh, not a duplicate fan-out)."""
    async with connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "DELETE FROM semantic_facts WHERE owner_user_id = %s AND source = %s",
                (owner_user_id, SEED_SOURCE),
            )
            await conn.commit()

    for entry in SEED:
        await semantic.insert_fact(
            owner_user_id=owner_user_id,
            scope="global",
            agent_id="*",
            fact=str(entry["fact"]),
            confidence=entry.get("confidence"),  # type: ignore[arg-type]
            source=SEED_SOURCE,
        )
    return len(SEED)


async def seed_if_empty(owner_user_id: str) -> int:
    """Apply SEED only if the owner has no semantic facts at all yet.

    Used by the server's startup hook to make `docker compose up` give a
    green DoD on a fresh DB without clobbering an owner who has hand-curated
    facts. Returns the number of facts inserted (0 if skipped).
    """
    async with connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT 1 FROM semantic_facts WHERE owner_user_id = %s LIMIT 1",
                (owner_user_id,),
            )
            existing = await cur.fetchone()
    if existing is not None:
        log.debug("seed.skip_nonempty", owner=owner_user_id)
        return 0
    count = await _insert_seed(owner_user_id)
    log.info("seed.bootstrap_inserted", owner=owner_user_id, count=count)
    return count


async def _run() -> None:
    settings = load_settings()
    await init_pool(settings.database_url)
    try:
        count = await _insert_seed(settings.owner_user_id)
        log.info("seed.done", owner=settings.owner_user_id, count=count)
    finally:
        await close_pool()


def main() -> None:
    structlog.configure(processors=[structlog.dev.ConsoleRenderer()])
    try:
        asyncio.run(_run())
    except Exception as exc:
        log.error("seed.failed", error=str(exc))
        sys.exit(1)


if __name__ == "__main__":
    main()
