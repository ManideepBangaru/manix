# ADR-0014 — Direct-to-agent mode is a second graph

**Date:** 2026-09-13
**Status:** Accepted
**Supersedes:** the `@agent-name` mention-syntax entry in `DEFERRED.md`

## Context

Every conversation went through the supervisor: a router LLM call, then a plan,
then dispatch. That is right when you do not know who should answer, and pure
overhead when you do. The owner asked to be able to talk to one deepagent
directly and have it use its own sub-agents, with the supervisor **fully
bypassed** — no routing call, no chitchat node, no `emit_final` wrapper.

The UI already implied this existed. `Composer.tsx` rendered a styled chip
reading `auto-route` with a chevron, and it was an inert `<span>` — no handler,
no menu, nothing behind it. Two neighbouring buttons (Attach, slash-command)
were equally inert.

## Decision

**A second graph**, `agent`, registered in `langgraph.json` beside `supervisor`,
in `harness/direct.py`. Three nodes: `begin` → `dispatch` → `emit`.

The graph is **agent-agnostic**. It reads `configurable.agent_id` from run
config inside the node rather than being built per agent, so there is one
compiled shape and nothing to invalidate when an agent is edited. Per-agent work
still goes through `build_subagent` and its version-keyed cache.

`begin` exists solely to seal a `call_id` into state. `invoke_subagent` requires
an id that is stable across replays — it *is* the subagent's `checkpoint_ns` —
and a node that re-runs on resume cannot mint one. This mirrors how the
supervisor seals call_ids into its plan.

Binding is **per thread, not per message**, carried in run config (for the
graph) and in run metadata (so it lands on the thread and survives a reload).
The picker locks as soon as the thread has a message.

## Alternatives rejected

**`force_agent` flag on the supervisor graph.** The supervisor's state is
plan-shaped — `stages`, `stage_outputs`, `stage_index`, dependency splicing —
and none of it applies to a direct turn. A bypass would leave every one of those
channels carrying a meaningless value on every direct turn, and the "fully
bypassed" requirement would be untrue: the graph traversal still happens.

**One graph + N assistants.** The most native LangGraph answer: assistants are
server-persisted in Postgres, accept a free-form `config.configurable`, and
threads already carry `metadata.assistant_id`. Rejected because it requires
lifecycle-syncing an assistant row per agent on every create, rename and delete
— real bookkeeping with its own failure modes — to buy something a thin second
graph provides with none.

**Per-message `@agent-name` mentions** (the original `DEFERRED.md` plan).
Per-message addressing means a single thread can interleave routed and direct
turns, which makes "what is this thread" unanswerable and the checkpoint
namespaces inconsistent. A per-thread binding is the simpler mental model and
the one the existing chip already implied.

## Consequences

- A direct turn costs one dispatch. No router call, no router tokens.
- The Activity Panel needed a `direct` mode: its reducer opens a turn **only**
  on `router_decided`, so the direct graph emits one too. Adding a new event
  kind instead would have been silently dropped — `isActivityLogEntry` is an
  allowlist with `default: return false` and the reducer switch has no
  exhaustiveness check.
- Post-turn memory extraction had to be re-provided. It is scheduled from
  `chitchat_node` and `emit_final_node`, neither of which runs here, so a direct
  thread would otherwise have silently stopped learning.
- **No `MISSING:` marker reaches a direct agent.** The task string is the raw
  user message, so the router's under-specification marker — which `ask_user`'s
  strategy block reads as its ask/don't-ask switch — is never present here. The
  block therefore treats an absent marker as "nobody checked", not as "the
  request is complete", and falls back to the agent's own judgement. A rule that
  said "no marker, don't ask" would have made a direct agent unable to clarify
  anything, ever.
- A thread cannot change mode after its first message. Stated in the UI as a
  disabled chip with a tooltip rather than left to be discovered.
- The two dead composer buttons were removed rather than left. Three inert
  controls in one composer teaches people the UI lies.
- Fault isolation, the per-dispatch deadline and the HITL interrupt bridge are
  shared with the supervisor via `_run_guarded`, so they cannot drift apart.

## Verification

`tests/test_direct_graph.py` — verbatim answer, the panel-opening event
sequence, pause/resume on a stable `call_id`, extraction scheduled, a deleted
agent failing cleanly, and a missing `agent_id`.
