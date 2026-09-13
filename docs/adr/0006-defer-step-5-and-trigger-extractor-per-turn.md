# ADR 0006 — Defer Step 5 (document feedback UI); extractor fires per supervisor turn

**Date:** 2026-05-23
**Status:** Accepted
**Classification:** Tweak (re-sequences the memory rollout; no data model impact)

> **Amendment (2026-07-16, v1.9):** this ADR originally assumed *"the extraction
> call runs on the memory server (OpenAI), not on the supervisor's provider."*
> The DB-first refactor (ADR-0009/0010) moved provider API keys into the harness
> `models` table and let the user pick a default model of any provider — and with
> `OPENAI_API_KEY` now optional, the memory server's OpenAI-only extractor failed
> silently. So the **extraction LLM call moved into the harness**
> (`harness.memory_extract`, via `model_registry` — it now uses the user's
> **default catalog model**, any provider). The memory server still owns storage:
> the per-turn flow is now `prepare_extraction` (guards + cursor slice + current
> facts) → harness LLM → `apply_extraction` (insert + supersede, server remains
> the strictly-higher-confidence authority). No provider key crosses the MCP wire.
> The legacy in-process `extract_now`/`run_for_thread` (OpenAI) stays for the
> deferred document path and non-harness MCP clients. **Embeddings still use
> OpenAI** (`OPENAI_API_KEY`, optional) — similarity recall degrades without it,
> but fact extraction/storage no longer depends on it.

> **Amendment (2026-09-13, v1.12) — two corrections to Consequences.**
>
> 1. **"The call runs on the memory server (OpenAI) … so it does not inflate
>    supervisor latency" is no longer true**, and has not been since the v1.9
>    amendment above moved the extraction LLM call into the harness. It runs on
>    the user's default catalog model, in the harness process, scheduled
>    fire-and-forget from `emit_final` / `chitchat` (and, since v1.12, from the
>    direct graph's `emit`). Latency-to-first-*token* is still unaffected because
>    the call is scheduled after the answer is emitted, but the claim as written
>    named the wrong reason.
> 2. **The `source` cursor is no longer the storage mechanism for the
>    high-water mark**, only its label. See the amendment on
>    [ADR-0004](0004-extractor-in-process-no-redis.md): the thread mark lives in
>    `extraction_cursors` and advances on every apply, zero facts included. The
>    "free-form values are forbidden" rule is now enforced rather than stated —
>    `runner.parse_source` rejects anything that is not one of the two formats.
>
> Also: seeded facts shipped at confidence 0.95 while the extraction prompts cap
> the model at 0.95 and supersession requires *strictly* greater — making every
> seeded fact immortal. A fresh install shipped fabricated preferences that
> permanently outranked anything the user said. The seed ladder is scaled to
> 0.8/0.75/0.7, preserving its relative shape.

## Context

Two questions came up at the start of Step 5 implementation:

1. **Step 5 is UI-heavy.** It bundles four sub-deliverables — file upload,
   chat-side document summarisation, like/dislike/neutral chip wiring
   (with a control-plane route per ADR-0002), and next-turn retrieval via
   `recall_recent_documents` / `recall_similar_documents`. The retrieval
   wiring is the only piece Step 6 (background extractor) needs; the rest
   is frontend scope that can land later without blocking anything.
2. **Step 6 names "thread close" as the `extract_now` trigger.** The
   harness has no explicit thread-close concept today. The plan would
   require either a new control-plane route + UI button or a scheduler
   (which ADR-0004 forbids). Neither is appropriate at the v1 cost ceiling.

The owner asked to park Step 5 and proceed to Step 6 because Step 6's
benefit (semantic memory updates itself from conversation) is independent
of Step 5's UI work and unblocks the recall surface for every agent
immediately.

## Decision

**a. Defer Step 5 until a real driver shows up.** Concretely: a documented
need for in-chat document analysis, or the first time the owner wants to
share a document with an agent and have its feedback shape future
recommendations. Plan §5 Step 5 is marked deferred; `DEFERRED.md` carries
the entry with trigger conditions. The four memory-server tools that Step 5
would have driven (`record_document_interaction`,
`update_document_feedback`, `recall_recent_documents`,
`recall_similar_documents`) **stay in the server's tool surface** — they
shipped with Step 2 and remain reachable from Claude Desktop, MCP
Inspector, and any future client.

**b. Replace "at thread close" with "after every supervisor turn"** as the
`extract_now` trigger. Concretely: at the end of `chitchat_node` and
`emit_final_node` the supervisor calls `extract_now` over MCP with the
trailing transcript window, then invalidates the user-profile cache so
the next turn reads any new facts. The extractor is idempotent (it slices
the transcript on a structured `source` cursor — `thread:{thread_id}:up_to_msg:{last_message_id}`),
and the per-turn cost is bounded by cheap arithmetic guards inside the
extractor (skip if `<2` new messages, skip if last extract for this
thread was `<30s` ago, skip if the new slice contains no user assertions).

## Consequences

**Accepted:**
- The `extract_now` call adds one LLM round-trip to the tail of each
  supervisor turn. Bounded by the guards above to ~one call per
  meaningful user assertion — back-to-back chitchat ("ok", "thanks")
  collapses to no extraction. The call runs on the memory server (OpenAI),
  not on the supervisor's provider, so it does not inflate supervisor
  latency-to-first-token; only the post-final dead time.
- The `source` column on `semantic_facts` now carries structured values:
  `doc:{interaction_id}` for document-derived facts and
  `thread:{thread_id}:up_to_msg:{message_id}` for thread-derived facts.
  Free-form values are forbidden post-this-ADR.
- DoD wording shifts: Step 6's "mention a new fact in a thread, close it,
  new thread sees the fact" becomes "mention a new fact in a thread, send
  one more turn, new thread sees the fact" — the close ceremony is
  replaced by the next turn's tail trigger.

**Gained:**
- Step 6 unblocks the whole semantic-memory loop without dragging in
  Step 5's UI work. The end-user experience ("the agent remembers things I
  said last week") is delivered on the timeline that matters.
- Per-turn extraction matches user mental model: facts the user just
  shared are available on the *next* prompt, not after they explicitly
  close a thread. With no UI close button, "thread close" would in
  practice mean "never extract" for the owner.
- The memory server stays a closed system per ADR-0001 and ADR-0004 — no
  new processes, no scheduler, no UI surface added to compensate for
  Step 5's absence.

## Alternatives considered

- **Wait on Step 6 until Step 5 ships.** Rejected: the recall surface
  doesn't need Step 5 to be useful. The owner uses chitchat for most
  self-disclosure ("I'm vegetarian", "I prefer Vim over VSCode"); waiting
  on a file-upload UI to start extracting from those exchanges throws
  away every fact mentioned between now and whenever Step 5 lands.
- **Idle-timer extraction.** Fire `extract_now` after N minutes of no
  activity. Rejected by ADR-0004 ("no scheduler"). Would also miss the
  common case where the user closes the tab without idle-waiting.
- **Explicit "End Thread" button.** Rejected: requires the frontend work
  Step 5 deferral is meant to avoid, and the natural moment to act on a
  fact is the *next prompt*, not whenever the user remembers to click the
  button.
- **Trigger only on `record_document_interaction` writes.** Cheap, but
  fails the Step 6 DoD (no path from a chat-only fact to the next-thread
  recall) and effectively makes the extractor dead code until Step 5 ships.

## Reversal conditions

- The per-turn LLM cost becomes a measured problem (token spend dominates
  small-talk turns even with the guards). Revisit by either (a) sharpening
  the guards (require an explicit user assertion classifier before
  extracting), or (b) reverting to a true thread-close trigger if Step 5
  ships in the meantime.
- The owner asks to prioritise Step 5 — the deferral here is "until a
  driver shows up", not "permanently".
- A second non-harness client starts writing facts and we want a single
  canonical extract-trigger point that isn't tied to supervisor turns.
