# ADR 0001 — Memory lives in a standalone MCP server, not inside the harness

**Date:** 2026-05-21
**Status:** Accepted
**Classification:** Rebuild (replaces a previously locked decision)

## Context

The v1.0 architecture ([ARCHITECTURE.md](../../ARCHITECTURE.md)) locked memory as
an embedded LangGraph `Store` primitive inside the single LangGraph Server
process, with per-subagent `remember(fact)` and `recall(query)` tools wired by
the subagent factory. That plan is recorded in
[DEFERRED.md "Real persistence / semantic memory layer"](../../DEFERRED.md).

When the owner began designing the memory subsystem in earnest, two
requirements emerged that the embedded design cannot satisfy without
significant retrofit:

1. **Cross-client portability of personal memory.** The owner uses ChatGPT and
   other tools at work, and the harness for personal projects. The memories
   themselves — preferences, identity, document feedback, episodic events —
   should outlive any single client. If the harness is down, deprecated, or
   replaced, the memories must remain accessible to whichever MCP-speaking
   client the owner is using that day (Claude Desktop today, others tomorrow).
2. **Future product surface.** The owner has expressed the intent to
   potentially sell the memory service as a standalone product. That requires
   it to be deployable, billable, and consumable independently of the harness.

## Decision

The memory subsystem is a **separate application** — its own folder, its own
`pyproject.toml`, its own process, its own deploy unit. It speaks **MCP**
(streamable HTTP transport in dev) and is consumed by the harness via
`langchain-mcp-adapters` exactly the way any other MCP server is.

The harness retains LangGraph's `PostgresSaver` for **Tier 1** (working
memory — per-thread message history + per-thread agent state) because that
is intrinsic to the LangGraph runtime and not user-visible "memory." Tiers
2–4 (semantic facts, episodic events, procedural overlay) live in the memory
server.

## Consequences

**Accepted:**
- Two deployment units instead of one; v1.0's "single Docker container" claim
  is now "two Docker containers + Postgres."
- Slightly higher latency on memory reads (an extra hop), mitigated by a thin
  client-side cache in the harness for hot reads.
- A trust boundary appears between harness and memory server. Auth is bearer
  token in v1; `owner_user_id` is derived from the token, never from tool
  arguments.

**Gained:**
- Claude Desktop (and any future MCP-speaking client) can read the owner's
  memories with zero harness involvement.
- A future "Memory as a Service" product is shippable without un-tangling
  embedded code.
- The multi-tenant trust boundary is at the server edge — where it should be
  if this ever becomes a subscription product — rather than retrofitted onto
  an embedded library.

## Alternatives considered

- **Embedded LangGraph `Store` inside the harness** (the prior plan).
  Rejected because it makes the memories a private asset of the harness.
  Reachable from Claude Desktop only by writing a separate MCP shim that wraps
  the harness's internal Store, which is more code, not less, and re-couples
  the two.
- **Embedded with an MCP endpoint mounted in the harness.** Reachable from
  Claude Desktop, but the memories die with the harness process. Loses the
  "useful when the harness is down" property and the standalone-product path.

## Reversal conditions

If any of the following hold, revisit this decision:
- Owner abandons the "memory survives the harness" goal AND the "sell it
  separately" goal.
- The cross-process latency becomes a measured problem that caching cannot
  fix.
- A LangGraph primitive emerges that gives all the same properties without a
  second process (e.g. a native MCP-exposed `Store`).
