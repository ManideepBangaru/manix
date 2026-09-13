# ADR-0015 — Reasoning is durable panel content, not a live ticker

**Date:** 2026-09-13
**Status:** Accepted — spike resolved 2026-09-13, implementation in progress
**Amends:** the "Reasoning Stream — per-agent opt-in extended thinking" plan in `DEFERRED.md`
**Relates to:** [ADR-0001](0001-subagent-panel-narrates-how-not-what.md)

## Context

The Activity Panel narrates *how* a turn was answered: the router's rationale,
which specialists ran, the brief each was given, which tools they called, how
long each took, and — as of 2026-09-13 — what they asked the user and what the
user picked. All of that is durable in `activity_log`, so a turn from last week
still renders.

What it does not show is the model's own reasoning. The owner asked for it, in
those words, and explicitly asked to see it **for previous sessions** — not only
while a run is in flight.

`DEFERRED.md` already carries a plan for this ("Reasoning Stream"). Its
technical core holds up: LangChain normalises Anthropic `thinking` blocks and
OpenAI `reasoning` summaries into a standard `content_blocks` entry of type
`"reasoning"`, streamable via `stream_mode="messages"`. Two things in it do not.

**First, it is a live-only design.** It emits `subagent_reasoning_chunk` custom
events and accumulates them into a `reasoningPreview` field on the frontend
row. Custom events die with the browser session. We have just been bitten by
exactly this with `ask_user`: the questions and answers streamed live, looked
correct during the run, and were simply absent on reload — and the transcript
could not be salvaged to cover it, because ADR-0001's slimming had made it
lossy. A reasoning feature built the same way would satisfy "watch it think"
and fail the actual request.

**Second, it treats the `nostream` tag as a sequencing detail** ("configure the
model *before* applying the `nostream` tag"). That conflates two different
things: `thinking={...}` is model configuration, `nostream` is a stream filter.
Whether a `nostream`-tagged model's reasoning blocks reach
`_emit_message_chunk` is an empirical question the plan assumes away.

## Decision

**Reasoning is stored, not streamed — a durable `activity_log` entry, bounded.**

1. **Per-agent opt-in**, as originally planned: additive `reasoning_enabled`
   and `reasoning_budget` columns on `agent_configs`, surfaced in the agent form
   gated on provider capability. Off by default: most models don't support it,
   and it costs latency and tokens.

2. **Capture in `subagent_dispatch`, persist via `_dispatch_return`.** A new
   `subagent_reasoning` entry written once per dispatch, alongside
   `subagent_asked_user` — the same mechanism, for the same reason. Live custom
   events may *also* be emitted for in-flight liveness, but they are an
   optimisation, never the record.

3. **Hard budget, enforced at capture.** Reasoning is verbose: a 5 000-token
   thinking budget is roughly 20 KB per model call, and a dispatch makes
   several. `activity_log` is cumulative for the life of the thread and re-sent
   on every `values` stream event — storing raw reasoning there recreates
   precisely the cost that `_project_message` was written to eliminate. So:
   a per-dispatch cap (proposed 4 KB, matching the existing per-message
   transcript cap), head-retained with an explicit `[truncated]` marker, and a
   `reasoning_truncated` flag so the panel can say so rather than implying the
   model thought that little. LangSmith keeps the unabridged trace; that is
   what it is for.

4. **Rendered collapsed, inside the existing subagent row**, below the brief and
   above the tool rows. Never expanded by default, and never in the chat bubble.

## Why this does not reopen ADR-0001

ADR-0001 bars the subagent's **answer text** from the panel, because it would
duplicate the `emit_final` bubble and make the panel a second, competing
rendering of the same content. Reasoning is a different block type that is
*not* in the final answer — LangChain separates them at the content-block level,
and the answer bubble never contains reasoning. ADR-0001's own deferred entry
names reasoning as "the only sanctioned path back to streaming text in the
panel". This ADR takes that path and narrows it further: stored, capped,
collapsed.

The line to hold: if a future change finds itself putting `type: "text"` blocks
into `activity_log`, that is answer text and ADR-0001 forbids it.

## Spike result — resolved 2026-09-13

**Does a `nostream`-tagged model's reasoning reach `_emit_message_chunk`?
Yes.** The gate is open; capture stays where the ADR wanted it.

The tag turns out to act in one place only, and it is not the one that matters
here (`langgraph/pregel/_messages.py`):

- **Model-level callbacks are gated.** `on_chat_model_start` refuses to register
  the run when `nostream` is on the tags, so `on_llm_new_token` and `on_llm_end`
  both no-op. That is what kills token-by-token streaming — ADR-0001's
  invariant, intact.
- **`on_chain_end` is not gated.** When the *node* finishes it emits every
  `BaseMessage` in the node's state update, with no `nostream` check anywhere in
  that path. The complete final `AIMessage` therefore lands on the messages
  channel exactly once, carrying both its `tool_calls` and its `content_blocks`.

Verified end to end against the installed LangGraph, including that LangChain
normalises Anthropic's `{"type": "thinking"}` into a standard `reasoning`
content block. Kept as `backend/tests/test_nostream_reasoning_reach.py` so a
LangGraph upgrade that adds a `nostream` check to `on_chain_end` fails loudly
rather than silently emptying the panel.

**Two consequences.**

1. `_emit_message_chunk` sees **whole messages, never deltas**. This also
   explains the existing tool chips: they arrive one event per node completion,
   not per token — they were never really "live" in the token sense.
2. There is therefore **no watch-it-think ticker available**, and none is
   wanted. Reasoning arrives already finished, which is exactly the shape a
   store-not-stream design consumes. The fallback plan (move capture to the
   messages `invoke_subagent` returns) is unnecessary.

**Amendment, 2026-09-13 (same day).** The capture point above was wrong, and
the spike did not reach far enough to catch it. LangGraph's node-end emitter
drops anything produced inside a **nested** graph unless the stream asks for
`subgraphs=True` (`if not self.subgraphs and len(ns) > 0: return`), and
deepagents nests its agent loop — so the subagent model's own message never
reached `_emit_message_chunk` and capture was always empty, with every flag,
provider and transport correct. The spike's finding stands (a `nostream` model's
finished message *is* emitted at node end); it just measured a single-node graph
and so never exercised the namespace gate.

Capture therefore reads the **final messages** on the subagent's returned
state, which carry everything it produced regardless of namespace and depend on
nothing about streaming. That was listed above as the fallback; it should have
been the first choice.

## Consequences

- Two additive columns on `agent_configs`; a migration, but no data change and
  no non-additive edit. `agent_configs.version` bumps on the new fields like any
  other, so the lock-config-per-thread rule is unaffected.
- One additive `activity_log` event kind, on a channel that already has an event
  vocabulary and an append reducer.
- Thread checkpoints grow by up to 4 KB per reasoning-enabled dispatch. Agents
  without the flag are unchanged.
- Cost and latency rise for opted-in agents. That is the user's choice to make
  per agent, which is why it is a per-agent column and not a global setting.
