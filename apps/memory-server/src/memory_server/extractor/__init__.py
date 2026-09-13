"""Background semantic-fact extractor (Step 6, ADR-0006).

Runs in-process per ADR-0004. Two entry points:

  - :func:`run_for_document` — fire-and-forget extraction over a single
    `document_interactions` row. Triggered by
    `record_document_interaction` via `asyncio.create_task`.
  - :func:`run_for_thread` — awaitable extraction over a transcript slice.
    Triggered synchronously by the `extract_now` MCP tool at the tail of
    every supervisor turn so the next turn sees fresh memory.

Both call into :func:`_extract_and_apply`, which is the only function that
talks to the LLM and to the storage layer. Idempotency is per source kind:
documents by existence of their `source` on `semantic_facts`, threads by the
`extraction_cursors` high-water mark (migration 004). Either way a process
restart mid-run is recovered by the next trigger — see ADR-0004.
"""

from .runner import (
    ExtractionResult,
    PrepareResult,
    TranscriptMessage,
    apply_extracted,
    prepare_thread_slice,
    run_for_document,
    run_for_thread,
)

__all__ = [
    "ExtractionResult",
    "PrepareResult",
    "TranscriptMessage",
    "apply_extracted",
    "prepare_thread_slice",
    "run_for_document",
    "run_for_thread",
]
