# ADR 0004 — The fact extractor runs in-process; no Redis, no arq, for v1

**Date:** 2026-05-21
**Status:** Accepted
**Classification:** Tweak (changes the extractor's deployment shape; no schema impact)

> **Amendment (2026-09-13, v1.12):** "the extractor queries *what facts have not
> yet been derived from this interaction* before producing new ones" described
> one mechanism, and it only ever worked for one of the two source kinds.
> Idempotency is now explicitly per kind:
>
> * **Documents** (`doc:{interaction_id}`) — an existence check on
>   `semantic_facts.source`. A document summary is immutable and extracted once,
>   ever, so "have we ever done this" is the whole question. Unchanged in effect;
>   the query is now an equality match against a new index rather than a prefix
>   `LIKE`.
> * **Threads** (`thread:{tid}:up_to_msg:{mid}`) — a real high-water mark in
>   `extraction_cursors` (memory-server migration 004), written on **every**
>   apply including one that produced zero facts. The old shape derived the
>   cursor from the `source` of the most recently inserted fact, which meant a
>   zero-fact extraction — the common outcome by the extractor prompt's own
>   description — advanced nothing, and the same slice was re-sent every turn.
>   That is the opposite of idempotent.
>
> `apply_extraction` is also an MCP tool, so its `source` argument is now parsed
> and validated rather than trusted, and an already-applied source is a no-op.
> Before, any retry double-inserted the whole batch.
>
> Everything this ADR actually decided — in-process, no Redis, no scheduler,
> fire-and-forget, errors never fail the triggering request — stands.

## Context

The memory plan's Step 6 proposed a background extractor implemented as
`arq` (Redis-backed task queue) running as a separate worker process. That
would make the memory server a two-process deployment unit and add Redis
to the stack.

The owner's broader architecture (ADR-0001 notwithstanding) is ruthless
about minimizing process count. The v1 extraction load is sparse — a few
events per day from document feedback and thread closes, not a sustained
workload that justifies a broker, retry queue, or scheduler.

## Decision

The extractor is an `extractor/` submodule **inside the memory-server
process**. MCP tools that write extraction-triggering rows call
`asyncio.create_task(extractor.run(interaction_id))` before returning
success. Extraction runs in the same Python process as the FastMCP server,
asynchronously to the request that triggered it.

Extraction is **idempotent by design**: the extractor queries "what facts
have not yet been derived from this interaction" before producing new
ones. A process restart mid-extraction is recovered by the next trigger
re-running on the same source row.

Extraction errors are caught and logged; they never fail the request that
triggered them.

## Consequences

**Accepted:**
- Lost work on process restart is possible — mitigated by idempotent
  re-runs on the next trigger.
- No durable retry queue. A transient LLM error on extraction is logged
  and recovered only when the next write or thread close reuses the same
  source row.
- No cron-style scheduled extraction in v1 (no "nightly digest"). If we
  want that later, we add it then.

**Gained:**
- Memory server stays one process. ADR-0001's "two apps, two processes"
  property holds — adding a worker would have made it three.
- No Redis. No second container in the memory-server deploy unit.
- Bring-up time and ops surface stay small.

## Upgrade trigger

Move to `arq` + Redis (or equivalent) when any of these hold:

- Multi-user — concurrent extractions exceed what one process comfortably
  parallelizes.
- Extraction LLM calls become long enough that we want them off any sync
  path even at the in-process level.
- We need retry semantics beyond "next trigger reruns it" (e.g. exponential
  backoff, dead-letter queue, alerting on stuck tasks).
- We need cron-style scheduled extraction (nightly compaction, weekly
  digest).
