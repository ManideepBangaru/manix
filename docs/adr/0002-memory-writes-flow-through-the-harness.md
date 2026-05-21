# ADR 0002 — All memory writes from the browser flow through the harness

**Date:** 2026-05-21
**Status:** Accepted
**Classification:** Tweak (clarifies the runtime path; data model unchanged)

## Context

The memory architecture plan ([docs/plans/memory-architecture-plan.md §4.1](../plans/memory-architecture-plan.md))
originally read "Frontend calls `update_document_feedback` on the MCP server"
for the document feedback chip. Taken literally, that means the browser holds
a memory-server bearer token and makes a cross-origin MCP call.

That conflicts with three properties we want to keep:

1. **Server-side secrets.** The memory-server bearer token is a credential.
   Per [CLAUDE.md](../../CLAUDE.md) "Do not put raw secrets in the database"
   and the broader posture that secrets stay server-side, the browser must
   not see it.
2. **Observability.** Every meaningful action should be traceable in
   LangSmith and visible in the harness's structured logs. A direct
   browser→memory-server write bypasses both.
3. **Single-client trust model (v1).** ADR-0001 establishes that the memory
   server has one trusted client per owner in v1: the harness. Adding the
   browser as a second client to satisfy a single chip click breaks that
   invariant.

## Decision

All memory writes originating from user actions in the harness UI go through
a harness control-plane route. The route holds the memory-server bearer
token, validates ownership, and forwards the call to the memory server.

For the document feedback case specifically:
`POST /threads/{thread_id}/feedback` on the harness → memory server's
`update_document_feedback` tool.

Memory **reads** during agent reasoning continue to flow through the agent
itself (subagent → memory server tool call), which is already
server-mediated and already traced.

## Consequences

**Accepted:**
- One additional control-plane route per write-from-UI path. For v1, this is
  just the feedback chip.
- Browser pays a single round-trip to the harness instead of to the memory
  server. Latency is comparable; both are localhost in dev.

**Gained:**
- Memory-server token never leaves the backend.
- Feedback writes appear in LangSmith and harness logs.
- No CORS configuration on the memory server; it accepts only
  trusted-server callers in v1.
- The "single trusted client per owner" property from ADR-0001 holds.

## Alternatives considered

- **Direct browser → memory server.** Rejected for the reasons above.
- **Synthetic supervisor turn.** The chip click materialises as a tool call
  in the supervisor's thread, the supervisor's middleware writes through to
  the memory server. Gives time-travel coverage of the feedback action.
  Worth considering in v2; over-engineered for v1.

## Reversal conditions

- A second non-harness client (other than Claude Desktop, which is
  read-only-via-resources in v1) needs to issue writes. At that point per-client
  tokens replace the single bearer.
- We decide feedback events should be replayable via time travel — then
  upgrade to the synthetic-supervisor-turn pattern.
