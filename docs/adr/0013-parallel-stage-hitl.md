# ADR-0013 — Parallel-stage HITL: ask while siblings keep working

**Status:** Accepted (2026-08-29)
**Supersedes/amends:** lifts the parallel-stage deferral recorded in
[ADR-0012](0012-hitl-resume-through-imperative-dispatch.md); the interrupt
bridge itself is unchanged.

## Context

ADR-0012 shipped the interrupt bridge that made `ask_user` and tool-approval
actually pause and resume — but only for **single-subagent stages**. When a
stage fanned out to more than one subagent, `invoke_subagent` refused to pause:

```python
if stage_size > 1:
    log.warning("subagent.hitl_in_parallel_stage_skipped", ...)
    return {..., "content": _PARALLEL_HITL_NOTE}
```

The subagent was stopped and its answer replaced with *"asking isn't supported
inside a parallel step yet."*

Two reasons were recorded for the deferral: correct resume would require
mapping each `interrupt_id → decision`, and the frontend could render only one
card. A third belief was implicit and load-bearing — that pausing one branch
would strand or cancel its siblings.

**This fired in production.** In thread `01a04477-42c8-77a3-80dd-886e1e068dcb`
the user asked for AI news *and* a movie recommendation. The router planned one
stage with two parallel tasks — and its own rationale said *"the movie request
lacks preference information, which should be preserved for the recommender to
resolve."* `movie-recommender` called `ask_user` with 3 questions and was killed
11ms later. The run reported `status=success` while delivering half an answer.

The router was not misbehaving. `router_prompt.py` rule 5 tells it to preserve
ambiguity because *"[the specialist] owns a structured clarifying-question tool
(`ask_user`) for exactly this"*, and rule 3 tells it to put independent
specialists in ONE parallel stage. The prompt actively steers toward a plan the
runtime then refuses to execute.

## Decision

Support HITL in parallel stages. Delete the guard rather than build machinery
around it — three probes against a real `StateGraph` showed the platform already
provides what ADR-0012 assumed was missing:

1. **Siblings are not cancelled.** A branch that interrupts pauses only itself;
   a slow sibling runs to completion *in the same superstep*. Probed: with one
   node interrupting immediately and another sleeping then writing, the sleeper's
   write was present in state at the pause.
2. **LangGraph's pending list is the queue.** Two simultaneous interrupts surface
   together, each with its own `Interrupt.id`. Resuming a **partial** map
   (`Command(resume={one_id: value})`) resolves that branch and leaves the other
   cleanly pending — so the UI can drain one at a time with no state of its own.
3. **The SDK already exposes it.** `@langchain/langgraph-sdk` provides
   `interrupts` (plural) beside `interrupt`, documented for precisely this case:
   *"When using Send() fan-out with per-task interrupt() calls, multiple
   interrupts may be pending simultaneously."* `stream.interrupt` is a
   convenience alias for `interrupts[0]`.

So the change is mostly subtractive.

**Backend.**
- Remove the `stage_size > 1` branch and `_PARALLEL_HITL_NOTE`.
- `stage_size` becomes dead and is removed from `invoke_subagent`,
  `run_subagent_node`, and `fan_out`'s `_stage_size` Send payload.
- Add `_tag_payload`: stamp `call_id`, `agent`, `agent_id` onto every interrupt
  payload. These are **overwritten, not defaulted** — they are facts of the
  dispatch raising the interrupt, not claims of whatever produced the payload.
  With one pause a stale value is harmless; with two it puts the wrong agent's
  name on a card, and the user answers the wrong question.

**Frontend.**
- Read `stream.interrupts` rather than `stream.interrupt`.
- Resume keyed by id: `command: { resume: { [id]: decision } }`, falling back to
  a bare value when no id is present (older backends, static breakpoints).
- Show `InterruptQueueBanner` when more than one is pending, so a second card
  appearing is expected rather than surprising.

## Consequences

**Good.** The router's rules 3 and 5 stop contradicting the runtime — the
scenario that failed in production now works as the prompt always described.
Requirement "ask while the other agent works in the background" is satisfied by
the platform, not by us: the sibling genuinely keeps running during the pause.
Net deletion of a special case, and `run_subagent` is now uniform whether a
stage has one subagent or five.

**Costs / limits.**
- Questions are answered **sequentially**, one card at a time. Simultaneous
  cards were rejected: they would need cross-resume client state, and answering
  in parallel invites contradictory answers to related questions.
- Each resume re-enters `run_subagent_node` from the top for every still-pending
  branch. Cheap (the checkpoint short-circuits completed work) but not free.
- `ASK_USER_BATCH_CAP` is still per dispatch, so an N-subagent stage can ask up
  to N batches per turn. Acceptable — each is one specialist's single batch —
  but it is the obvious lever if turns get chatty.

**Not addressed.** Strict lock-config-per-thread replay stays deferred. The
`agent.version_snapshot_failed` import bug surfaced in the same investigation
and was fixed separately the same day — `langgraph_runtime.ops.Threads` does not
exist in the deployed image, so the snapshot now goes through the LangGraph SDK
client (see the Design changelog). That fix added a per-thread lock precisely
because this ADR makes concurrent snapshots on one thread the normal case.

## Alternatives rejected

- **Teach the router to isolate ask-prone tasks into their own stage.** Cheap
  and would have fixed the reported symptom, but it degrades the plan (forced
  sequencing of genuinely independent work) to dodge a limitation that turned
  out not to exist. Worth keeping as guidance later; not as the fix.
- **Collect all answers client-side, submit one full resume map.** Fewer round
  trips, but needs client state across renders and gives up the natural queue
  the runtime already maintains. Partial resume works, so this buys nothing.
- **Auto-answer parallel asks with a default.** Tried during ADR-0012 and
  dropped; it re-introduces exactly the "invented preferences" failure that
  rule 5 exists to prevent.
