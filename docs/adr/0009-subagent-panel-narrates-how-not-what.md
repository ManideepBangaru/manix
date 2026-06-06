# ADR-0009: Subagent Activity Panel narrates the *how*, never the *what*

> **Renumbered.** Originally filed as ADR-0001, which collided with the memory-server's
> [ADR-0001](0001-memory-as-standalone-mcp-server.md). The two ADR sequences were merged into
> one monotonic series; this decision moved to 0009. Cross-references updated 2026-06-07.

**Status:** accepted

## Context

In the v1.2 Activity Panel, subagent answer tokens were leaking into `stream.messages` via LangGraph Server's `stream_mode="messages"` channel — every token a subagent emitted appeared in the supervisor's main message stream and rendered as a phantom assistant bubble *before* the supervisor's `emit_final` node landed the canonical `AIMessage`. Simultaneously, the same tokens were re-broadcast via the custom-event channel as `subagent_chunk` deltas to feed the panel's `livePreview` / "Thought Stream" box.

Net user experience: the same answer text appeared **twice** — first slowly typewritten in the panel as "model thoughts," then again in the bubble — which (a) made the panel feel redundant once the bubble landed, (b) caused the panel to stay visually expanded across the bubble's reveal with no useful "give way" moment, and (c) conflated "the agent's reasoning" with "the agent's answer."

LangChain documents two relevant levers:

- [`nostream` tag](https://docs.langchain.com/oss/python/langgraph/streaming#omit-messages-from-the-stream): chat models tagged `nostream` still run and produce output, but their tokens are omitted from `stream_mode="messages"`. Documented use case: *"You stream the same content through a different channel (custom UI messages) and want to avoid duplicate output in the messages stream."*
- [`filterSubagentMessages: true`](https://docs.langchain.com/oss/javascript/deepagents/frontend/subagent-streaming) on `useStream`: client-side filter, but assumes the deepagents tool-call subagent pattern (this codebase uses explicit `Send` to a `run_subagent` node instead).

## Decision

The Activity Panel narrates the *how* (which agents run, in which stage, what tools they call, how long they took). It does **not** carry the *what* (the agent's answer text). The answer lives in exactly one place: the supervisor's final `AIMessage` bubble produced by `emit_final`.

Two mechanical commitments enforce this:

1. **Backend.** Every subagent's chat model is wrapped with `.with_config(tags=["nostream"])` in `subagent_factory.py`. LangGraph Server omits those tokens from the outer `messages` stream. The supervisor's own models (router, chitchat) stay untagged so chitchat replies still stream into the bubble naturally.
2. **Frontend.** The reducer drops the `livePreview` / `liveBuffers` / `finalContent` rendering paths. `subagent_chunk` events stop being emitted; `subagent_tool_call` and `subagent_started` / `subagent_finished` remain. Panel content during a run = agent name + task + tool chips as they fire + elapsed timer + ambient liveness pulse.

The panel's behaviour is symmetric live vs. cold-load (no special-case backfill of `subagent_finished.content` into a preview box).

## Considered alternatives

- **Live preview of the answer (status quo, with collapse-on-final UX polish).** Keep streaming answer tokens to the panel, then fade-collapse on `final_emitted` and reveal the bubble. Rejected: same text twice is fundamentally awkward regardless of animation; scales poorly to multi-subagent parallel fan-out (panel becomes a wall of duplicated answer text).
- **Reasoning blocks only (Anthropic extended-thinking / OpenAI reasoning summaries).** Semantically clean separation between thinking and answer. Rejected *for now*: requires per-agent opt-in (real schema + UI work), most subagent models don't support it, and adds latency + token cost on every run. Deferred to v1.5 as "Reasoning Stream" — see `DEFERRED.md`.
- **Frontend-only filter by `langgraph_node` metadata.** Drop messages from `run_subagent` in `normaliseMessages`. Rejected: couples the frontend to supervisor internal node names; breaks when nodes are renamed; doesn't actually save bandwidth (tokens still cross the wire).

## Consequences

- The panel can feel quiet for subagents that don't call tools. This is the deliberate trade-off — ambient liveness (pulse/shimmer) carries dead-air. If dogfooding shows this is genuinely too quiet, the v1.5 "Reasoning Stream" entry in `DEFERRED.md` is the documented next step.
- Re-introducing answer-text into the panel requires a new ADR superseding this one. This rule is also encoded in `CONTEXT.md` under "Design rules (Activity Panel)".
- The previous DEFERRED entry "Live token streaming inside running subagent cards" is reversed by this decision and updated in place to point here.
