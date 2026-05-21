# Project glossary

The canonical language for this codebase. When a term here disagrees with a
term in conversation, the term here wins — or we change this file
deliberately. Implementation details do not belong in this file; see
`ARCHITECTURE.md` and the per-module READMEs for those.

---

## Harness

The personal multi-agent platform. A single LangGraph Server process that
hosts the **supervisor** and all user-created **subagents**, plus the
control-plane HTTP routes. It is a **client** of the memory server, never
its host.

## Memory server

A separate application (separate process, separate `pyproject.toml`) that
speaks **MCP** and owns Tiers 2–4 of memory. Any MCP-speaking client may
connect: the harness, Claude Desktop, future tools. See
[ADR-0001](docs/adr/0001-memory-as-standalone-mcp-server.md).

## Tier 1 — working memory

LangGraph checkpoint state for a thread: message history, agent state at each
superstep. Owned by the **harness**, backed by `PostgresSaver`. Not exposed
through the memory server. Lives and dies with the thread.

## Tier 2 — semantic memory

Long-lived **facts** about the owner: identity, preferences, style.
Owner-scoped, optionally further scoped to a specific agent. Lives in the
memory server. Examples: "vegetarian", "lives in Bangalore", "prefers
terse code reviews".

## Tier 3 — episodic memory

A log of **events** that happened: documents the owner interacted with,
decisions taken, notable conversations. Never auto-loaded; queried on
demand. Lives in the memory server.

## Tier 4 — procedural overlay

Per-owner **behavior tuning** for a specific agent — a prompt fragment
that shapes how an agent responds. Stored by the memory server, *rendered
into the prompt by the client*, not interpreted by the server.

Procedural overlays are **system-learned**, never owner-typed. The
extractor (deferred to Step 6) writes them from observed signals
(feedback chips, future implicit signals). The owner may supersede or
delete a procedural fact, but cannot author one. The v1 procedural
surface is read-only and empty by design — the extractor doesn't exist
yet, so there's nothing to read.

## Author-time vs. learned: the prompt-shaping boundary rule

Three mechanisms shape an agent's prompt. Use this rule to decide which
one a piece of guidance belongs in:

> Did the owner type it? **Yes** → it is a **system_prompt** (identity)
> or a **skill** (reusable behavior pack). **No** → it is a **procedural
> overlay** (system-learned behavior).

Examples:

| Guidance | Bucket |
|---|---|
| "You are a fitness coach who emphasizes recovery." | `system_prompt` |
| "When discussing macros, always include grams and percentages." | Skill |
| "The owner ignores recommendations longer than 200 words; trim more aggressively." | Procedural overlay |

This rule is the disambiguator any future contributor (human or agent)
should reach for when they're unsure where a behavior change lives.

## Skill

An Anthropic-style markdown pack attached to a specific agent config. Owned
by the harness (filesystem + DB row). Shapes agent behavior at config time,
not at conversation time. Contrast with **procedural overlay**, which is
per-owner, not per-agent-config.

## Owner

The single human using the system. Identified by an **opaque string** in
both the harness (`owner_id` column on every business table) and the memory
server (`owner_user_id` column). One ID space across both apps. In v1 the
value is the literal `'me'`; when auth lands, it becomes whatever subject
the auth provider issues — still a string. Never a UUID-typed column,
because the auth subject won't be a UUID.

## Subagent

A user-created `deepagent` instance with its own model, prompt, skills,
MCP servers, and tools. Created via the harness frontend; invoked by the
**supervisor** as a `transfer_to_<name>` tool.

## Agent slug

An immutable, human-readable identifier on every `agent_configs` row
(`[a-z0-9_-]+`, unique per owner). Set at creation, never editable in the
UI; `name` remains freely editable. The memory server stores facts and
procedural overlays under the slug, so renaming an agent never orphans its
memory. Claude Desktop and other external clients use the slug to talk
about an agent without needing the harness's PK.

## Bearer token (memory server, v1)

A single token per owner. The memory server derives `owner_user_id` from
the token and never from a tool argument. The calling subagent's identity
(`agent_id`) is passed as a tool parameter, hard-bound by the harness's
subagent factory at build time into the MCP-tool wrapper's closure — the
LLM cannot choose it. This is acceptable while the harness is the only
trusted writer; when an external non-Claude-Desktop client needs scoped
access, per-agent tokens replace this scheme (same trigger as OAuth).

## Supervisor

The single front-of-house agent. Plain `create_agent`, no deepagent
machinery. Routes user messages to one or more subagents in parallel or
sequence.

## MCP client (in the harness)

The harness uses `MultiServerMCPClient` from `langchain-mcp-adapters` to
talk to (a) per-subagent MCP servers configured by the user and (b) the
memory server. The memory server is just another MCP server from the
harness's perspective.
