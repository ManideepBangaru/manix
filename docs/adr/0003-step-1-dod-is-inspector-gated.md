# ADR 0003 — Step 1 of the memory rollout is Inspector-gated, not Claude-Desktop-gated

**Date:** 2026-05-21
**Status:** Accepted
**Classification:** Tweak (changes a DoD; no code or schema impact)

## Context

The memory plan's first milestone asserts the memory server is "useful on
its own" before the harness exists. The original DoD chose Claude Desktop
as the proof: attach `memory://user/profile` and ask a question.

Remote HTTP MCP support in Claude Desktop is gated by Claude.ai
subscription tier and Desktop version. Resource attachment from a remote
HTTP MCP is a newer surface than tool calls. If our DoD depends on Anthropic
product behavior on the owner's specific account, the DoD can fail through
no fault of the server we wrote.

## Decision

The gating DoD for Step 1 is **MCP Inspector**
(`@modelcontextprotocol/inspector`) — the protocol team's official testing
client. Inspector connects to any MCP server over stdio or HTTP, lists
tools and resources, and invokes them. If Inspector sees the tools and
the resource and they return correct results — including a round-trip
write-then-restart-then-read — the server is protocol-correct.

Step 1 covers **read and write** for Tier 2 semantic facts, not just
read. The read-only framing in the original plan left a write-side gap:
no LLM client could persist what the owner said in a conversation. The
tell-once-remember-forever property — the whole point of the memory
server being "useful on its own" — required the write tool from Day 1,
not after Step 4 (harness wiring) or Step 6 (extractor).

To make the write tool actually get used by LLM clients without
client-specific configuration, the `memory://user/profile` resource
body includes a **write-instructions preamble** alongside the fact
list. Attaching the resource gives both the read context and the write
nudge in one action — important because resources are the cleanest
"attach once and forget" surface in Claude Desktop and similar clients.

Claude Desktop is a **bonus** demo, not a gate. If it works on the owner's
plan tier and Desktop version, great. If it doesn't, that's a separate
follow-up task and does not block Step 2. The cross-thread persistence
test ("tell Claude your name in one thread, ask in a new thread the
next day") is a bonus DoD precisely because it depends on Claude
Desktop's tool-use behavior, which is not under our control.

## Consequences

**Accepted:** the "Claude Desktop works on day one" headline becomes
conditional. We still pursue it, just not as a blocker.

**Gained:** the proof loop is fully under our control. We can re-run
Inspector in CI later if we want. Server quality stops being entangled
with Anthropic's product rollout pace.

## Notes

- v1 memory server transport is HTTP only (streamable HTTP). Stdio support
  is added reactively if and only if a real client demands it. Inspector
  supports both; HTTP-only is sufficient.
- A "Claude Desktop attempted" line item lives in the Step 1 checklist
  alongside the Inspector gate. Failure to attach gets filed as a
  follow-up, not a Step 1 regression.
