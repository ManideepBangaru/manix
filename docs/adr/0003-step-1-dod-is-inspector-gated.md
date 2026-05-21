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
tools and resources, and invokes them. If Inspector sees the tool and
the resource and they return correct results, the server is protocol-correct.

Claude Desktop is a **bonus** demo, not a gate. If it works on the owner's
plan tier and Desktop version, great. If it doesn't, that's a separate
follow-up task and does not block Step 2.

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
