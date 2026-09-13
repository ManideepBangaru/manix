# ADR-0012 — HITL resume through the imperative subagent dispatch

**Status:** Accepted (2026-07-17)
**Supersedes/amends:** clarifies an unimplemented assumption in
[ADR-0007](0007-ask-user-hitl-via-builtin-tool.md) and
[ADR-0008](0008-ask-user-batched-asks.md).

> **Amendment (2026-09-13, v1.12) — what this bridge rests on.**
>
> The bridge depends on LangGraph propagating its private `__pregel_*` config
> keys from the dispatching node into the subagent's run, which is what makes a
> nested `interrupt()` surface at supervisor level and a `Command(resume=…)` find
> the paused namespace. **None of that is documented API.** It is verified
> against `langgraph 1.1.10` by the integration tests and nothing else, so treat
> a version bump as requiring a re-run of `tests/test_hitl_dispatch.py` rather
> than as routine. Re-evaluate at 1.2, which adds `TimeoutPolicy` and
> `error_handler` and is the first release likely to move this machinery.
>
> Two things have changed since this was written. **Parallel stages are no
> longer excluded** — see [ADR-0013](0013-parallel-stage-hitl.md); the "graceful
> note rather than pause" fallback is gone. And the bridge is now shared with the
> direct-agent graph ([ADR-0014](0014-direct-to-agent-mode.md)) through
> `_run_guarded`, so fault isolation, the per-dispatch deadline and interrupt
> handling cannot drift between the two entry points.
>
> Verified in v1.12: an interrupt raised **two** levels down — a sub-agent
> invoked through deepagents' `task` tool, not the agent itself — pauses and
> resumes correctly. Nothing in the bridge is level-aware and it did not need to
> be. The card is attributed to the agent rather than the helper, because
> `ask_user` stamps its payload from dispatch-scoped contextvars, which is the
> right answer for a user who has never heard of the helper.

## Context

The v1.5 supervisor is an explicit `StateGraph`. Its `run_subagent` node
dispatches each subagent by driving `build.graph.astream(...)` **imperatively**
inside a `Send`-fanned node (`harness.subagent_dispatch.invoke_subagent`), under
an isolated `checkpoint_ns = sub:<name>:<call_id>`. This gives us the ADR-0001
"narrate how, not what" live panel (per-chunk `StreamWriter` events) and keeps
each subagent's `messages` channel out of the supervisor's `messages`.

Human-in-the-loop is emitted correctly:

- `ask_user` (ADR-0007/0008) calls `interrupt(payload)`.
- Tool-approval wraps tools with `interrupt(...)` (`subagent_factory._wrap_tool`).
- The frontend detects `stream.interrupt.value`, renders `AskUserCard` /
  `HitlApprovalCard`, and submits `command: { resume: decision }`.

But the **dispatch seam never implemented resume**. `invoke_subagent` always
drove the subagent with a fresh `{"messages": [HumanMessage(task)]}` and never
threaded a `Command(resume=...)` back into the paused subagent. The
"re-enters after `Command(resume=...)`" behaviour was only ever a code comment —
confirmed absent across all git history. Consequences:

1. A subagent `interrupt()` did not cleanly **pause** the supervisor thread; it
   escaped the imperative `astream` as a node **error** (observed in LangSmith
   as an uncaught `GraphInterrupt` on the subagent's tool node).
2. Even had it paused, re-running `run_subagent` on resume restarted the
   subagent from scratch, discarding the pending interrupt.

`ask_user`'s "shipped" status (DEFERRED.md v1.6/v1.7) was validated only via the
**Test panel**, a *separate* `build_transient` + `GraphInterrupt`-catch path
(`control_plane/agents.py`) that previews the payload and never resumes. So the
gap survived: no test ever drove a real supervisor thread through an
`ask_user`/approval interrupt **and back**.

This surfaced when a user forced a small Ollama model (`gemma4:e4b`) onto a
movie-recommender agent; the model read the elicitation prompt literally and
called `ask_user`, hitting the latent break. It is **not** override-specific —
any model that reaches an `interrupt()` through the dispatch hit it.

## Decision

Add an **interrupt bridge** inside `invoke_subagent`. The imperative dispatch
stays (ADR-0001 panel and message isolation are preserved); the node itself
mediates the pause/resume:

1. On entry, read the subagent's persisted state via
   `build.graph.aget_state(child_cfg)` (LangGraph re-runs a node from the top on
   resume, so "code before `interrupt()` runs again" — the checkpoint is the
   truth for fresh-vs-resume).
2. **Fresh** (no pending interrupt, no prior messages) → drive with the task.
3. If the subagent is (or becomes) paused with a pending `Interrupt`, call the
   **supervisor-level** `interrupt(pending.value)`. This pauses the whole
   supervisor thread and surfaces the subagent's *own* payload to the frontend
   as `__interrupt__` — the same shape the cards already render, so **no
   frontend change** is needed for the single-subagent case. On resume it
   returns the decision.
4. Resume-drive the subagent with `Command(resume=decision)` under the same
   `checkpoint_ns`. Loop if the subagent interrupts again (tool-approval may
   fire per tool).

### Why not the native-subgraph pattern

LangChain's blessed pattern invokes the subagent via `.ainvoke()` and lets
LangGraph auto-propagate interrupt+resume, streaming the supervisor with
`subgraphs=True` for observability. It is more "correct" but relocates the
entire ADR-0001/0002 activity layer from manual `StreamWriter` emission onto
supervisor-level namespaced subgraph parsing — a large blast radius against a
locked, working observability design. The bridge is the smaller refactor that
makes HITL correct while leaving the panel untouched.

### Parallel-stage HITL is deferred

If two subagents in one stage interrupt simultaneously, correct resume needs a
`{interrupt_id: decision}` map (LangGraph "handling multiple interrupts") and a
frontend interrupt-queue. That is deferred (see DEFERRED.md). To avoid a
dangling turn in the meantime, an interrupt fired inside a parallel stage
(`stage_size > 1`) makes the subagent **stop with a graceful note** rather than
pause. (An earlier attempt to auto-resume the paused subagent with a safe
default was dropped: a nested `Command(resume=...)` does not reliably resume a
subagent *mid-run* — only inside an outer resume cycle, i.e. the single-stage
path — so it looped instead.) Single-subagent stages — the common case, and the
reported bug — get true HITL.

## Consequences

- `ask_user` and tool-approval HITL work end-to-end through the real supervisor
  dispatch, single-subagent stages.
- No supervisor state-schema change. `stream_mode` on the subagent drive is
  unchanged; interrupts are read authoritatively from `aget_state`.
- The `Send` payload gains `_stage_size` so the node knows whether it is in a
  parallel stage.
- New integration test drives a supervisor thread to an `ask_user` interrupt and
  resumes it — the test class that never existed.
- Follow-up: true parallel-stage HITL (interrupt-id-keyed resume + frontend
  queue).

## Verification notes (langgraph 1.1.10)

- `StateSnapshot.interrupts: tuple[Interrupt, ...]`, `Interrupt(value, id)`,
  `Command(resume=...)` confirmed against the installed package.
- The drive tolerates both interrupt surfacings: a yielded `__interrupt__`
  update and a raised `GraphInterrupt` from nested middleware — either way the
  pending payload is read back from `aget_state`.
