# Personal Agent Harness — Architecture

**Status:** v1.0 design locked; **implemented and shipped through harness v1.7** (router-plan-dispatch supervisor, parallel/sequential fan-out, persisted activity timeline, user-configurable sub-sub-agents, inline Test panel, batched Ask-User HITL) **plus a standalone memory MCP server** (`apps/memory-server/`, Steps 1/2/6). All post-v1.0 evolution is tracked in the **Design changelog** at the bottom of this file.
**Audience:** future you, future Claude, any engineer joining the project.
**Companion docs:** `CLAUDE.md` (terse facts + conventions), `DEFERRED.md` (postponed scope + shipped baseline), `README.md` (current status + next-phase summary), `CONTEXT.md` (domain glossary).

> ⚠️ **Reading guide — the narrative + diagrams below describe the v1.0 *design as locked*.** The system has since evolved. Where the body shows `transfer_to_*` supervisor tools, a "plain `create_agent`" supervisor, or "FIXED sub-sub-agents", treat that as historical: the **current** behaviour is a router-plan-dispatch `StateGraph`, direct `invoke_subagent` dispatch, user-configurable sub-sub-agents, and a separate memory MCP server. The **System context** and **Memory subsystem** sections and the **Design changelog** at the bottom are kept current and are authoritative where they conflict with the v1.0 narrative.

---

## What we're building

A self-hosted multi-agent platform where the owner can spin up domain-specific AI agents (movie recommender, fitness coach, research assistant, etc.) by configuring a model provider, system prompt, skills, MCP servers, and tool set — all from a frontend. A single supervisor agent fronts every conversation and routes to one or more of the user's subagents based on the query. Every agent gets durable conversation memory, time-travel through past states, and human-in-the-loop interrupts on tool calls.

User-visible capabilities at v1:

Create / edit / delete agents from a form. Chat with any of them through a single supervisor surface (no agent picker). Switch threads, resume conversations days later. Approve or reject tool calls inline. Click any past supervisor message to fork the conversation from that point. View per-agent threads in a sidebar. Attach skills (Anthropic-style markdown packs) and MCP servers per-agent. Mix providers freely — one agent on Anthropic, another on local Ollama, etc.

Designed so that flipping to a multi-tenant subscription model later is additive (`subscriptions` table + auth + a billing webhook), not a rebuild.

## Goals & non-goals

**Goals:**
- Single configurable runtime that handles all agents — no code change to add an agent
- Powerful subagents (planning + virtual filesystem + sub-sub-agent delegation) via `deepagents`
- Native HITL and time travel — no custom plumbing
- Multi-tenancy-ready data model from day one
- Local Docker deploy in under 10 minutes from `git clone`
- Provider portability (OpenAI / Anthropic / Google / Ollama) with one swap point

**Non-goals (v1):**
- Authentication, multi-user
- Public agent marketplace
- ~~Long-term semantic / episodic memory layer~~ — **shipped** post-v1.0 as a standalone memory MCP server (`apps/memory-server/`, Steps 1/2/6). See **Memory subsystem** below + the changelog.
- Per-step subagent time travel (supervisor message-boundary only)
- ~~User-configurable sub-sub-agents~~ — **shipped** in v1.5 (`agent_sub_subagents`).
- Per-agent prompt templating language
- Cloud deploy (containers are cloud-ready, but v1 ships local Docker Compose)

---

## Why LangGraph + deepagents

The four hardest requirements — multi-turn state, HITL interrupts, conversation forking, durable persistence — reduce to four LangGraph primitives: `StateGraph`, `interrupt()`, `aget_state_history` + checkpoint-id replay, and `PostgresSaver`. Building any one of these on top of raw provider SDKs is months of work and a permanent maintenance cost. `init_chat_model` covers all four target providers with one API, which means provider switching is a DB column rather than a switch statement.

For each user-created agent we want **planning, scratch space, and sub-task delegation** — that's exactly what `deepagents` adds on top of LangChain's agent runtime: `write_todos` planning, virtual filesystem (`ls`/`read`/`write`/`edit`), and `task` for spawning sub-sub-agents. Building any of those independently is non-trivial.

The supervisor stays a plain `langchain.agents.create_agent` (the LangChain v1 successor to `langgraph.prebuilt.create_react_agent`). It's a router, not a worker. Heavy planning at the supervisor level would slow every interaction and duplicate what subagents already do.

The only non-LangChain piece is the **control plane** (CRUD on agents, skills, MCP configs). That's plain HTTP — no LangChain primitive applies. It's mounted as custom HTTP routes inside LangGraph Server via `langgraph.json`'s `http` field, so we ship one service, not two.

---

## System context

```mermaid
graph TB
    User[Owner — solo for v1]

    subgraph Browser
      UI["NextJS App Router<br/>chat (forked agent-chat-ui) + admin (CRUD)"]
    end

    subgraph "Harness container (LangGraph Server)"
      LGS["LangGraph Server<br/>• supervisor (router-plan-dispatch) + subagent runtime<br/>• control-plane HTTP routes (/agents, /skills, /threads, /settings)<br/>• memory_client → memory-server (MCP)"]
      FS["data/skills/me/...<br/>(SKILL.md folders + assets)"]
    end

    subgraph "Memory container"
      MEM["memory-server<br/>FastMCP + Starlette · :8765 /mcp (bearer)<br/>• semantic facts + episodic docs<br/>• in-process extractor + OpenAI embeddings"]
    end

    subgraph "Data (one pgvector/pg16 Postgres + redis)"
      PG[("db: harness<br/>• checkpoints (PostgresSaver)<br/>• agent_configs, skills, agent_skills, agent_mcp_servers,<br/>  agent_builtin_tools, agent_sub_subagents<br/>• users, subscriptions, user_supervisor_settings")]
      MDB[("db: memory<br/>• semantic_facts<br/>• document_interactions (pgvector)")]
      RED[("redis 7<br/>LangGraph runtime")]
    end

    subgraph External
      OAI[OpenAI]
      ANT[Anthropic]
      GOO[Google AI]
      OLL["Local Ollama<br/>:11434<br/>(host.docker.internal)"]
      MCP["MCP Servers<br/>(per subagent)"]
      LS[LangSmith]
    end

    User -->|HTTPS| UI
    UI -->|"useStream / useThreads (SDK)"| LGS
    UI -->|"REST: /agents, /skills, /threads, /settings"| LGS
    LGS --> OAI
    LGS --> ANT
    LGS --> GOO
    LGS --> OLL
    LGS -->|"tool calls"| MCP
    LGS -->|"MCP: recall_user_facts / extract_now"| MEM
    LGS -.->|traces| LS
    LGS <--> PG
    LGS <--> RED
    LGS <--> FS
    MEM <--> MDB
    MEM -->|"embeddings + extraction"| OAI
```

> The harness and memory-server are **separate containers** sharing one Postgres server but **separate logical databases** (`harness` vs `memory`). `redis` backs the LangGraph production runtime. OpenAI is a hard dependency of the memory-server (embeddings + extraction) independent of which provider any agent uses.

---

## Topology — supervisor over deep-agent subagents

```mermaid
graph TB
    User([User])

    subgraph "User's Supervisor (one per user; per-user in DB)"
        SUP["create_agent<br/>model: claude-haiku-4-5 (default)<br/>system_prompt: routing instructions + parallel/sequential examples<br/>tools: dynamically generated transfer_to_*"]
    end

    subgraph "User-created subagents (deep-agents)"
        DA1["movie-recommender<br/>create_deep_agent<br/>model + tools + MCPs + skills"]
        DA2["fitness-coach<br/>create_deep_agent<br/>model + tools + MCPs + skills"]
        DA3["..."]
    end

    subgraph "Sub-sub-agents (FIXED defaults in v1)"
        SSA1["research-agent"]
        SSA2["summarizer"]
    end

    subgraph "External"
        LLMs["OpenAI / Anthropic /<br/>Google / Ollama"]
        MCPs["MCP servers<br/>(per subagent)"]
    end

    PG[("Postgres<br/>SHARED PostgresSaver<br/>+ control-plane tables")]

    User -->|"chat message via agent-chat-ui"| SUP
    SUP -->|"transfer_to_movie-recommender(task)"| DA1
    SUP -->|"transfer_to_fitness-coach(task)"| DA2
    SUP -->|"..."| DA3

    DA1 -->|"task('research X')"| SSA1
    DA1 -->|"task('summarize Y')"| SSA2
    DA2 -.-> SSA1
    DA2 -.-> SSA2

    DA1 --> LLMs
    DA2 --> LLMs
    DA1 --> MCPs
    DA2 --> MCPs

    SUP -.->|checkpoint| PG
    DA1 -.->|checkpoint| PG
    DA2 -.->|checkpoint| PG

    style SUP fill:#fef3c7,stroke:#d97706,color:#000
    style DA1 fill:#dbeafe,stroke:#2563eb,color:#000
    style DA2 fill:#dbeafe,stroke:#2563eb,color:#000
    style DA3 fill:#dbeafe,stroke:#2563eb,color:#000
```

Yellow = supervisor. Blue = user-created deep-agents. **Crucially, supervisor and all subagents share one `PostgresSaver` instance** — that's what makes HITL interrupts unwind cleanly across the boundary.

> ⚠️ **Superseded (v1.1).** This diagram shows the original `transfer_to_*` ReAct topology. As of v1.1 the supervisor is a `StateGraph` (`router → chitchat | stage_runner → run_subagent ⇉ collect_stage → emit_final`) and subagents are dispatched directly via `invoke_subagent` under isolated `checkpoint_ns`, not via `transfer_to_*` tools. Sub-sub-agents are user-configurable (v1.5), not fixed. See the **Design changelog**.

---

## Inside one subagent

```mermaid
graph TB
    subgraph "One user-created subagent (e.g. 'Fitness Coach')"
        DA["deepagent core<br/>(react loop wrapping create_agent)"]
        Plan["write_todos<br/>(planning tool — built in)"]
        FS["virtual filesystem<br/>ls / read_file / write_file / edit_file<br/>(state-backed — survives across turns within thread)"]
        SubAg["task tool<br/>(spawn sub-sub-agents from the FIXED v1 defaults)"]
        UserCfg["per-agent user config:<br/>system prompt<br/>skills (always-loaded + discoverable)<br/>MCP servers<br/>builtin tools<br/>provider + model"]
        Model["LLM via init_chat_model<br/>(Anthropic / OpenAI / Google / Ollama)"]
    end

    DA --- Plan
    DA --- FS
    DA --- SubAg
    DA --- UserCfg
    DA --- Model

    style Plan fill:#dbeafe,stroke:#2563eb,color:#000
    style FS fill:#dbeafe,stroke:#2563eb,color:#000
    style SubAg fill:#dbeafe,stroke:#2563eb,color:#000
```

Blue = comes free with `deepagents`. White = user-defined config.

---

## Memory subsystem (added post-v1.0)

Long-term memory was an explicit v1.0 *non-goal*; it shipped afterward as a **standalone MCP server** (`apps/memory-server/`) rather than an embedded LangGraph `Store`. See `ADR-0001` (memory lives in a standalone MCP server), `ADR-0002` (browser memory writes flow through the harness), `ADR-0004` (extractor runs in-process, no Redis/arq), `ADR-0006` (defer Step 5 doc-feedback UI; fire the extractor per supervisor turn), and `docs/plans/memory-architecture-plan.md` for the full tier plan.

**What.** A separate `FastMCP` + Starlette service (`:8765`, streamable HTTP at `/mcp`, bearer auth) that owns the long-term memory tiers and exposes them as MCP tools/resources. Any MCP client (the harness, Claude Desktop, MCP Inspector) can use it. It owns its own logical database (`memory`) on the shared Postgres server.

**Why standalone, not embedded.** Memory is reusable across clients and has a different lifecycle, dependency set (OpenAI SDK for embeddings + extraction, pgvector), and failure domain than the harness. Keeping it behind the MCP boundary means the harness depends on a protocol, not a library, and the same memory is reachable from non-harness clients. It also fails soft: every memory call in the harness returns empty on error, so the chat turn never breaks.

**Tiers + storage.**
- **Tier 2 — `semantic_facts`:** user-global (`scope='global'`) and agent-scoped durable facts with `confidence`, a structured `source` cursor (for idempotent extraction), and `superseded_by` (never hard-delete; a strictly-higher-confidence fact supersedes the loser, and the default read filters `superseded_by IS NULL`).
- **Tier 3 — `document_interactions`:** episodic event log of document summaries with optional like/dislike feedback and a `VECTOR(1536)` embedding (`text-embedding-3-small`, ivfflat cosine index) for similarity recall.

**Tools / resource.** `recall_user_facts(scope?, agent_id?)`, `record_document_interaction(...)`, `update_document_feedback(...)`, `recall_recent_documents(...)`, `recall_similar_documents(query_text, ...)`, `extract_now(thread_id, transcript)`; resource `memory://user/profile`.

**The extractor (Step 6, ADR-0006).** An in-process, OpenAI structured-output orchestrator (`gpt-4o-mini` default). Pre-LLM guards: ≥2 new messages, ≥1 user message, and a 30s per-thread rate limit. Idempotency via the `source` cursor (`thread:{thread_id}:up_to_msg:{message_id}` monotonic per thread; `doc:{interaction_id}` once per document). It returns telemetry (`inserted_ids`, `superseded_ids`, `skipped`, `skip_reason`) so callers can invalidate caches.

**Harness wiring (`harness/memory_client.py`).** The harness is a plain MCP client over the bearer-authed HTTP transport:
- **Recall (pre-model):** the `chitchat` node calls `get_user_profile_block(user_id)` and splices the assembled fact block into its system prompt (60s TTL cache; fail-soft to empty).
- **Write (post-turn):** both `chitchat` and `emit_final` schedule `trigger_extract` **fire-and-forget** (an `asyncio` task tied to no node return) over the trailing transcript slice, so the next turn sees fresh memory with no added user-perceived latency.

```mermaid
graph LR
    subgraph Harness
      CH[chitchat node]
      EF[emit_final node]
      MC[memory_client]
    end
    MEM["memory-server (MCP, :8765)"]
    MDB[("db: memory<br/>semantic_facts + document_interactions")]
    OAI[OpenAI]

    CH -->|"get_user_profile_block (recall)"| MC
    EF -->|"trigger_extract — fire & forget (write)"| MC
    CH -.->|"trigger_extract"| MC
    MC -->|"recall_user_facts / extract_now"| MEM
    MEM <--> MDB
    MEM -->|"embeddings + extraction"| OAI
```

**Deferred (Step 5).** The in-chat document-upload + feedback-chip UI is parked (ADR-0006); the four Tier-3 tools remain reachable from any MCP client. See `DEFERRED.md`.

---

## Component selection

| Subsystem | Choice | Why this | Rejected | Why not |
|---|---|---|---|---|
| Top-level orchestration | Supervisor (`langchain.agents.create_agent`) over N subagents | Multi-agent routing with native parallel/sequential tool calls | Single configurable graph | Doesn't compose; each agent isolated and weaker |
| User-agent runtime | `create_deep_agent` | Planning + VFS + sub-agent delegation built-in | bare `create_agent` | No planning, no scratch space — too weak for project-shaped tasks |
| LLM abstraction | `init_chat_model` | Unified API for all four providers | Direct SDKs | 4× the code, 4× the divergent APIs |
| Subagent invocation | Compiled subagent graph wrapped as `transfer_to_*` tool | Cleanest LangGraph pattern; both ends share checkpointer; HITL bubbles correctly | `langgraph-supervisor` library | Younger API, deepagent worker support uncertain — wrap manually |
| Checkpointer | `PostgresSaver` | Production-grade, gives time-travel and persistence for free | `MemorySaver` | Loses everything on restart |
| Long-term memory | **Standalone memory MCP server** (`apps/memory-server/`) | Reusable across MCP clients; isolated deps + failure domain; fails soft | Embedded LangGraph `Store` | Library coupling; not reachable from non-harness clients (ADR-0001) |
| Tools — MCP | `MultiServerMCPClient` from `langchain-mcp-adapters` | Per-agent MCP server list, one client | Custom MCP plumbing | Reinventing |
| Tools — builtin | LangChain community tools registered by name | Frontend toggles by name, backend resolves to instance | Hard-coded list per agent | Doesn't scale |
| Subagent registry build | Naive list-all (all owned/subscribed agents become tools) | Fine for ≤10 agents, simplest path to v1 | Semantic-search-then-delegate | Overkill for v1 (deferred to v1.5) |
| Sub-sub-agents | Defaults (`research-agent`, `summarizer`) **+ user-configurable** (`agent_sub_subagents`, shipped v1.5) | Useful out of the box; per-agent override when needed | Fixed-only | Single biggest ceiling on subagent depth |
| Backend runtime | Self-hosted LangGraph Server (`langgraph build` → Docker) | `useStream`/`useThreads`/agent-chat-ui work unchanged; thread/run/checkpoint REST surface is free | Custom FastAPI | Loses SDK hooks |
| | | | LangGraph Platform managed | Vendor lock for a personal harness |
| Control plane | Custom HTTP routes inside LangGraph Server | One service, one Postgres pool | Separate FastAPI app | Needless second service |
| Frontend | NextJS App Router + `agent-chat-ui` (forked) | LangGraph SDK hooks work out of the box | Building chat UI from scratch | Months of work |
| Auth | None for v1; NextAuth-ready schema | Solo mode = simplest possible v1 | NextAuth from v1 | Premature, slows weekend ship |
| Observability | LangSmith | LLM-specific tracing + eval harness | OpenTelemetry-only | Loses LLM eval surface |
| DB | PostgreSQL 16 | Checkpoints + control plane in one engine | Splitting stores | Ops complexity for no gain |
| Default supervisor model | `claude-haiku-4-5-20251001` | Mini-class — handles dependency reasoning for parallel/sequential delegation | Nano-class (gpt-5-nano etc.) | Flakes on dependency reasoning |
| | | | Frontier (Opus, gpt-4o) | Wasted intelligence + cost on a routing job |

---

## State schema

```python
from typing import Annotated, TypedDict
from langgraph.graph.message import add_messages
from langchain_core.messages import BaseMessage


class SupervisorState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    pending_tool_calls: list[dict] | None  # populated when HITL gate fires


class SupervisorConfig(TypedDict):
    user_id: str             # = 'me' in v1
    supervisor_model: str    # default 'claude-haiku-4-5-20251001', overridable per-user


class SubagentConfig(TypedDict):
    user_id: str
    agent_config_id: str
    agent_config_version: int  # locked at thread creation; do NOT change mid-thread
    require_tool_approval: bool
```

`user_id`, `agent_config_id`, etc. ride in `RunnableConfig.configurable` — they are trust boundaries, not state, so they don't get persisted in checkpoints by accident.

---

## Data model

| Table | Key columns | Notes |
|---|---|---|
| `users` | `id`, `email`, `created_at` | Single row in v1 (`id='me'`); future NextAuth-managed |
| `user_supervisor_settings` | `user_id`, `supervisor_model`, `routing_prompt`, `created_at`, `updated_at` | Per-user supervisor config |
| `agent_configs` | `id`, `owner_id`, `name`, `description`, `agent_kind` (`subagent`), `provider`, `model`, `model_params jsonb`, `system_prompt`, `visibility` (`private` v1), `require_tool_approval`, `subagent_enabled`, `version`, `created_at`, `updated_at` | The agent definition. `version` increments on edit. |
| `skills` | `id`, `owner_id`, `name`, `description`, `version`, `folder_path`, `created_at`, `updated_at` | Filesystem path is source of truth; row is index/metadata only |
| `agent_skills` | `agent_id`, `skill_id`, `load_mode` (`always` \| `discoverable`) | Many-to-many |
| `agent_mcp_servers` | `agent_id`, `name`, `url`, `auth_secret_ref`, `enabled` | `auth_secret_ref` points to env var name, never raw secret |
| `agent_builtin_tools` | `agent_id`, `tool_name`, `config jsonb` | `tool_name` resolves to a registered LangChain tool |
| `subscriptions` | `user_id`, `agent_id`, `tier`, `started_at`, `ended_at` | **Exists but empty in v1.** Forward-compat for sharing model. |
| LangGraph-managed | `checkpoints`, `checkpoint_writes`, `checkpoint_blobs`, `threads`, `runs` | Created by `PostgresSaver.setup()` |

**Thread metadata** stores `{agent_config_id, agent_config_version, owner_id}` — that's how chat history gets scoped per-agent on the frontend, and how the lock-config-per-thread rule gets enforced.

**Multi-tenancy query pattern** (the listing of agents the supervisor has access to):

```sql
SELECT * FROM agent_configs
WHERE owner_id = :user_id
   OR id IN (
     SELECT agent_id FROM subscriptions
     WHERE user_id = :user_id AND ended_at IS NULL
   )
   OR visibility = 'public'
```

In v1 only the first clause matches (`owner_id = 'me'`). When multi-user flips on, the same query works — no schema migration to existing tables.

---

## Wiring pattern (prose)

**Supervisor build at the start of each chat turn.** The supervisor for user `me` is built lazily from `agent_configs WHERE owner_id = 'me' OR id IN (active_subscriptions) OR visibility = 'public'`. For each row, we build the deepagent (memoized per `(agent_config_id, version)` with TTL) and wrap it as a `transfer_to_<name>(task: str)` tool. The tool body invokes the deepagent's compiled graph with the parent thread's `RunnableConfig` (so they share a checkpointer and inherit the parent thread context), passing the `task` argument as the initial human message, and returns the deepagent's final AI message content as the tool result. The supervisor itself is then `create_agent(model=init_chat_model(supervisor_model), tools=transfer_tools, system_prompt=routing_prompt, checkpointer=checkpointer)`, also memoized per user with a short TTL.

**The supervisor's compiled graph is what `agent-chat-ui` chats with via `useStream`.** From the frontend's perspective, nothing exotic: one thread, one stream, messages come in, tool calls come in (which happen to be `transfer_to_*` calls), tool results come in. The deepagent's internal steps stream too — they appear as nested events under the tool call, which agent-chat-ui already renders sensibly.

**Cache busting.** When you edit a subagent's config (POST/PATCH `/agents/:id`), we increment `agent_configs.version` and bust the memoized entry for the old version. The next turn picks up the new config. Existing in-flight threads keep using the version they snapshotted (the lock-config-per-thread rule).

---

## Parallel and sequential subagent invocation

Both come from native LangGraph behavior — no custom logic.

**Parallel.** Modern LLMs natively emit multiple tool calls in a single assistant message when the user query has independent subtasks ("recommend a movie AND tell me my workout for today"). LangGraph's `ToolNode` executes them in parallel by default. Our supervisor inherits this for free.

**Sequential.** When subtasks have dependencies ("based on my fitness goal, recommend a movie I can do cardio to"), the supervisor's react loop calls the first subagent, gets the result, then calls the second with the first's output baked into the next prompt. This is the default react agent loop — also free.

**The catch:** the supervisor model has to be smart enough to *decide* parallel vs. sequential. Nano-class models flake on this. That's why the v1 default is `claude-haiku-4-5-20251001` (mini-class), and why the routing prompt includes explicit examples like:

```
- "Recommend a movie and what should I eat for dinner" → call movie-rec and meal-planner in parallel
- "Plan my workout based on the diet you suggested" → call meal-planner first, then workout-planner with that result
```

---

## Time travel — how it works

LangGraph's `PostgresSaver` writes a checkpoint after every superstep on the supervisor graph. Two operations give us the Claude.ai experience:

**List the timeline.** `await graph.aget_state_history(supervisor_thread_config)` returns an iterable of `StateSnapshot` objects, each with a `checkpoint_id`, the messages at that point, and metadata. The frontend renders these as nodes in a right-side timeline, message preview on hover, "fork here" on click.

**Fork from a checkpoint.** Invoke the graph with:

```python
config = {
    "configurable": {
        "thread_id": new_uuid,
        "checkpoint_id": old_checkpoint_id,
    }
}
```

LangGraph copies the state up to `old_checkpoint_id`, applies the new input, runs forward. Original thread is untouched. New thread is independent.

**v1 limit:** forking happens at supervisor-message granularity only. A subagent's internal steps live in its own state but are surfaced to the user as a single tool call event. Per-step subagent drill-down is `DEFERRED.md` v2 work.

---

## HITL — how it works

A `require_tool_approval` flag lives on each agent config. When a subagent is built, its tool nodes are wrapped to consult this flag.

**Flow.** Subagent emits a tool call. The wrapper checks `require_tool_approval`. If true, it calls `interrupt({"tool_calls": [...], "agent_id": "...", "rationale": "..."})`. LangGraph pauses the subagent run, returns control upward through the `transfer_to_*` tool wrapper, which surfaces the interrupt to the supervisor. The supervisor's tool call is now in a paused state; the frontend's `useStream` sees the interrupt event. UI renders inline approve / reject / edit-args under the supervisor's `transfer_to_*` call. User clicks approve → frontend calls resume with `Command(resume="approve")` — the interrupt unwinds in reverse order, subagent picks up its tool call, completes, returns, supervisor continues.

**Key requirement that makes this work:** supervisor and all subagents share the same `PostgresSaver` instance. If they didn't, the interrupt couldn't unwind cleanly across the boundary, and resume would not find the right paused state. **This is non-negotiable.**

---

## Skills — how they work

A skill is an Anthropic-style markdown pack: a folder containing `SKILL.md` (YAML frontmatter with `name`, `description`, `version`; markdown body) plus optional asset files (`references/`, `scripts/`, etc.).

**Storage.** Filesystem at `backend/data/skills/<owner_id>/<skill_id>/`. The DB holds metadata only (id, name, description, version, folder_path) — the body is read from disk at runtime. This is intentional: skills are version-controllable, editable in any IDE, and survive DB resets.

**Per-agent assignment.** A row in `agent_skills(agent_id, skill_id, load_mode)`. Two load modes:

- **`always`.** At subagent build time, the SKILL.md body is appended to the deepagent's `instructions` parameter. Asset files are preloaded into the virtual filesystem (so the agent can `read_file('references/X.md')` mid-conversation).
- **`discoverable`.** At subagent build time, the skill is registered as a `load_skill_<name>` tool whose description is the SKILL.md frontmatter description. The agent invokes it when it judges the skill relevant; on invocation, the body is appended to the next assistant message's context and assets are loaded into the VFS.

The discoverable mode is what scales — an agent with 50 attached skills doesn't pay the prompt-bloat cost upfront. The always mode is for foundational identity-shaping skills ("you are a fitness coach with this philosophy").

**Skill CRUD.** The `/skills` control-plane routes accept POST with frontmatter + body, validate the YAML, write the folder to disk, insert the metadata row. PUT updates folder + row atomically. DELETE removes folder + row + agent_skills entries.

---

## MCP integration

Per agent, a list in `agent_mcp_servers`: each row has `name`, `url`, `auth_secret_ref`, `enabled`. At subagent build time, we construct a `MultiServerMCPClient` from the list:

```python
client = MultiServerMCPClient({
    row.name: {
        "url": row.url,
        "transport": "sse" or "streamable_http",  # detected
        "headers": {"Authorization": f"Bearer {os.environ[row.auth_secret_ref]}"} if row.auth_secret_ref else {},
    }
    for row in mcp_rows if row.enabled
})
tools = await client.get_tools()
```

The tools returned go into the deepagent alongside builtin tools.

**Secrets.** `auth_secret_ref` is the **name of an environment variable**, not a secret value. The backend container has env vars set; the DB only stores the reference. v1.5 may swap env-vars for a pluggable backend (Doppler / SOPS / Vault) — see `DEFERRED.md`.

---

## Multi-tenancy posture

**v1 (now).** Solo mode. No login. `user_id = 'me'` baked into a few well-defined places (the chat session creation, the agent CRUD authz check). Single seeded user row.

**v2 (additive).** Drop in NextAuth, populate `users` table on signup, replace `user_id = 'me'` with the session's user id. The visibility model + subscriptions table already exist — sharing requires inserting subscription rows and adding a billing webhook.

**Schema invariants enforced today:**
- Every business-data table has `owner_id`
- `agent_configs.visibility` is in v1 always `private` but the column exists
- `subscriptions` table exists and is empty in v1
- The agent-listing query already includes the future-friendly clauses (they just match nothing in v1)
- Every API route accepts/derives `user_id` (even if it's hardcoded `'me'` for now)

This is what "designed once, doesn't need to be rebuilt for the subscription model" means concretely.

---

## Frontend structure & engagement layer

**Routes (NextJS App Router):**

```
/                        → redirects to /chat
/chat                    → most-recent thread, sidebar of all threads grouped by primary subagent
/chat/[threadId]         → specific thread; right rail = time-travel timeline; HITL approval inline
/agents                  → grid of registered subagents with active/inactive toggle (subagent_enabled)
/agents/new              → multi-step create form (provider/model → prompt → skills → MCPs → tools → review)
/agents/[id]             → edit form + this agent's recent threads + delete
/skills                  → skills library (your reusable packs)
/skills/[id]             → skill editor (monaco-based SKILL.md editor with frontmatter validation)
/settings                → supervisor model, routing prompt override, default provider, env-var status
```

**Engagement-layer choices** (per `ui-craft` toolkit):

| Boundary | Latency class | Pattern |
|---|---|---|
| Chat token rendering | 2–10s | Streaming via `useStream` — token-by-token bubble fill |
| Thread switch | 400ms–2s | **Skeleton message list** that mirrors loaded thread shape |
| Send message | <100ms perceived | **Optimistic UI** — user message appears instantly; retry affordance on error |
| Fork from checkpoint | 400ms–2s | Skeleton + inline confirmation step ("This creates a new thread from this point") |
| Agent CRUD save | 400ms–2s | Inline saving indicator + toast on success |
| HITL approval | n/a (blocking on user) | Inline approve/reject/edit-args card under the supervisor's tool call |
| Skill body edit (monaco) | local | Standard editor; no async |

**No bare spinners anywhere.** Spinners say "we're computing"; skeletons say "your content is on its way and here's its shape." Pick the one that fits.

---

## API surface (backend)

**LangGraph SDK endpoints** (auto-generated by LangGraph Server):

```
POST /threads                       # create thread
GET  /threads                       # list threads
GET  /threads/{id}                  # get thread state
GET  /threads/{id}/history          # checkpoint history (drives time travel)
POST /threads/{id}/runs/stream      # stream a run (drives chat)
POST /threads/{id}/runs/cancel      # cancel
DELETE /threads/{id}                # delete
```

**Custom HTTP routes** (mounted via `langgraph.json` `http`):

```
GET    /agents                      # list owned + subscribed + public agents
POST   /agents                      # create
GET    /agents/{id}
PATCH  /agents/{id}                 # bumps version
DELETE /agents/{id}

GET    /skills                      # list owned skills
POST   /skills                      # create (writes folder to disk)
GET    /skills/{id}
PATCH  /skills/{id}                 # updates folder
DELETE /skills/{id}

GET    /agents/{id}/skills          # list attached skills with load_mode
POST   /agents/{id}/skills          # attach
DELETE /agents/{id}/skills/{skill_id}

GET    /agents/{id}/mcps            # list attached MCP servers
POST   /agents/{id}/mcps
PATCH  /agents/{id}/mcps/{mcp_id}
DELETE /agents/{id}/mcps/{mcp_id}

GET    /agents/{id}/tools           # list attached builtin tools
POST   /agents/{id}/tools
DELETE /agents/{id}/tools/{tool_name}

GET    /settings/supervisor         # user_supervisor_settings
PATCH  /settings/supervisor

GET    /tools/builtin               # list of registered builtin tools (catalog)
GET    /providers                   # list of supported providers + their models
```

---

## Observability

**LangSmith from day one.**

- Every run traces. Tags: `user_id`, `agent_config_id`, `thread_id`, `is_supervisor` boolean.
- Per-agent project naming (`harness-{owner_id}-{agent_name}`) so you can filter traces by agent.
- One LangSmith dataset stub per agent kind. Populate it as you use the system. Use it later for routing-quality (did the supervisor pick the right subagent?) and answer-quality evals.

**Backend logs.** `structlog` with JSON output. Standard fields: `timestamp`, `level`, `event`, `user_id`, `request_id`, `agent_id`, `thread_id`. One `request_id` per HTTP request, propagated through.

**One alert.** "If LangSmith reports any run with `error_type = "auth"` from a provider in the last hour, send a desktop notification." Trivial scope, but it's the production-readiness bare minimum.

---

## Risks & known limitations

**Routing failures.** Supervisor picks the wrong subagent or refuses to delegate. Mitigation: clear routing prompt with examples, LangSmith routing-quality eval dataset, `@agent-name` mention syntax planned for v1.5 as escape hatch.

**Latency stacking.** Three round-trips minimum (supervisor → subagent → maybe sub-sub-agent) where v0.1 had one. Mitigation: small fast supervisor model, aggressive streaming, no synchronous post-processing, per-agent latency tracking via LangSmith.

**Cost stacking.** Same shape. Mitigation: cheap supervisor, per-agent model cost visible in UI when threads are listed, monthly cost dashboard in v1.5.

**Prompt-context bloat in supervisor.** Every registered subagent contributes a tool definition. At 30+ agents this gets expensive on every turn. Mitigation: v1.5 semantic-search-then-delegate path documented in `DEFERRED.md`.

**Deepagent API stability.** `deepagents` is younger than core LangGraph. The API has shifted before. Mitigation: wrap deepagent construction in `subagent_factory.py` so a future shift is one file's worth of change. Verify against current docs before locking pin in `pyproject.toml`.

**Checkpoint bloat.** Multi-level graphs write more checkpoint data per turn. Postgres handles this fine for personal harness; at multi-tenant scale we'd add a checkpoint-pruning policy. Not v1 work.

**Ollama Docker reachability.** On Mac/Windows, backend container reaches Ollama via `host.docker.internal:11434`. On Linux, needs `--add-host=host.docker.internal:host-gateway` or `network_mode: host`. Documented in README. Test-connection button in the agent form is the fastest debug path.

**MCP secret leakage if shared.** When multi-user flips on, an agent owner's `auth_secret_ref` doesn't leak (it's an env var on the backend), but if an MCP server itself returns sensitive data and the agent is shared, the subscriber sees that data. Out of scope to solve in v1, but flagged as a future security concern in `DEFERRED.md`.

---

## Implementation plan

**Order:**

1. Postgres + migrations (`001_init.sql`)
2. `db.py` + `models.py` (Pydantic schemas)
3. `checkpoint.py` (PostgresSaver setup)
4. `skill_loader.py` (filesystem reader, frontmatter parser, load-mode dispatcher)
5. `subagent_factory.py` (`build_subagent(config) -> CompiledGraph`)
6. `subagent_as_tool.py` (wrap subagent as `transfer_to_*` tool)
7. `supervisor.py` (`build_supervisor(user_id) -> CompiledGraph`)
8. `tools/builtin.py` + `tools/defaults.py` (sub-sub-agent definitions)
9. `langgraph.json` (graph registration + custom HTTP routes)
10. Control-plane routes (`agents`, `skills`, `mcps`, `threads`, `settings`)
11. Tests: happy-path per node + integration test for one full chat turn
12. Backend Dockerfile
13. Frontend NextJS scaffold
14. `agent-chat-ui` integration
15. Admin pages (agents list, agent form, skills list, skill editor, settings)
16. Time-travel right rail
17. Inline HITL approval card
18. Engagement layer polish (skeletons, optimistic UI)
19. Frontend Dockerfile
20. `docker-compose.yml`
21. README walkthrough

**MVP cut line:** steps 1–14 give a working chat with one hand-rolled agent in the DB. Steps 15+ make the harness usable without DB poking.


---

## Design changelog (post-lock)

### 2026-05-09 — LangChain v1 alignment

**Change.** Supervisor migrated from `langgraph.prebuilt.create_react_agent` to `langchain.agents.create_agent` (LangChain v1 LTS, released 2026-04-20). The deepagents internal runtime now wraps `create_agent` rather than `create_react_agent` (transitive — deepagents 0.5.x).

**Why.** `create_react_agent` is deprecated in LangGraph v1; `create_agent` is the v1 successor with the same semantics plus a middleware system (`before_model` / `after_model` / `wrap_tool_call`). Backward-compatible at runtime, but the floors in `pyproject.toml` were misdocumenting the actual installed API surface.

**Impact.** Renamed import + parameter (`prompt` → `system_prompt`). HITL wrapper, checkpointer plumbing, parallel/sequential tool-call semantics, and `transfer_to_*` pattern are unchanged. Pin floors tightened to 1.x with semver caps.

**Classification.** Tweak — no topology change; one call site touched.

### 2026-05-12 — Supervisor v1.1: Router-Plan-Dispatch

**Change.** Supervisor replaced from `langchain.agents.create_agent` (ReAct loop with `transfer_to_<name>` tools) to an explicit `langgraph.StateGraph` with six nodes: `router` → (`chitchat` | `stage_runner` → `run_subagent` ⇉ `collect_stage` → … → `emit_final`). Subagents are no longer exposed as supervisor tools; they're dispatched directly via `harness.subagent_dispatch.invoke_subagent` under an isolated `checkpoint_ns = sub:<agent>:<call_id>`.

**Why.** Two user-observed bugs in v1.0:

1. *Supervisor re-polished subagent responses.* The ReAct loop ran an extra LLM turn after the `transfer_to_<name>` tool returned, rewriting the specialist's answer. The new `emit_final` node is non-LLM and emits the subagent's content verbatim (single subagent: passthrough; multi: `## <name>` sections, no paraphrasing).
2. *Duplicate "user" bubble appeared in the chat thread.* In v1.0 the subagent was invoked with `{"messages": [HumanMessage(task)]}` on the parent's `thread_id` with default `checkpoint_ns=""` → the subagent's internal Human turn was written into the same `messages` channel the UI streams. Setting a distinct `checkpoint_ns` per call isolates the subagent's message channel; only `chitchat` and `emit_final` ever append to the supervisor `messages`.

Also adds a `chitchat` node so the supervisor can answer greetings/meta questions without forcing delegation, and preserves parallel + sequential multi-subagent execution via typed `stages` (outer list = sequential; inner list = parallel via `Send`).

**Impact.**

- `backend/src/harness/supervisor.py` rebuilt (public API `build_supervisor` / `make_supervisor_graph` unchanged).
- `backend/src/harness/subagent_as_tool.py` removed; logic moved to new `backend/src/harness/subagent_dispatch.py`.
- New `backend/src/harness/router_prompt.py` (`PlanLLM` / `TaskSpecLLM` Pydantic schemas + router/chitchat system prompts).
- `harness.models.SupervisorState` updated to carry `plan` / `stage_index` / `stage_results`.
- Locked invariants preserved: shared `PostgresSaver`, HITL `interrupt()` across the supervisor↔subagent boundary, lock-config-per-thread (version snapshot logic moved verbatim into `subagent_dispatch`), LangSmith per-agent project tagging, naive list-all registry build.
- Time-travel UX improves — supervisor `messages` is now strictly Human / AI(final).

**Classification.** Refactor — topology rewritten, but external API surface (`langgraph.json` graph factory, control plane, frontend SDK calls) is unchanged.

**Deferred.** Typed inter-stage data channel (router currently inlines stage-A's expected output into stage-B's `task` string). See `DEFERRED.md`.

### 2026-05-12 — Supervisor v1.2: Activity Timeline

**Change.** Added an append-only `activity_log` channel to `SupervisorState`. Each node (`router`, `chitchat`, `stage_runner`, `run_subagent`, `collect_stage`, `emit_final`) writes structured `ActivityEvent` entries describing what it did. Subagents' final transcripts (their internal messages — tool calls, intermediate AI turns, results) are captured at the end of `invoke_subagent` and travel back inside the `subagent_finished` event, capped at 120 messages / 4 KB per message.

Frontend gains `ActivityTimeline.tsx` + `SubagentCard.tsx`. Each assistant message renders a collapsible "Activity" card beneath it showing the router decision, every dispatched subagent (one card each), and on expand each subagent's transcript. The in-progress turn's timeline renders above the typing skeleton with the currently-running card open by default.

**Why.** Make the team's reasoning visible. Users couldn't see *which* specialist answered, *why* the supervisor routed there, or *what* a specialist did internally before producing its final answer. With multi-agent fan-out (v1.1) this gap got worse — a multi-section answer gave no way to see what each specialist did in parallel. Persisting in supervisor state (not just live custom events) means reopening a thread still shows the timeline.

**Impact.**

- `backend/src/harness/models.py` — `SupervisorState` gains `activity_log` channel; new `ActivityEvent*` TypedDicts.
- `backend/src/harness/supervisor.py` — every node emits `activity_log` writes; final `AIMessage`s now carry explicit ids that activity events reference for turn pairing.
- `backend/src/harness/subagent_dispatch.py` — `invoke_subagent` returns serialized transcript (capped) alongside content.
- `frontend/components/chat/ActivityTimeline.tsx`, `frontend/components/chat/SubagentCard.tsx` — new.
- `frontend/components/chat/Chat.tsx` — slices `activity_log` per turn (pairs by AIMessage id), renders timeline under each assistant turn + the live in-progress turn.
- `frontend/app/globals.css` — `pulse` keyframes for the running-status dot.

No DB migration. No new dependency. HITL, time travel, lock-config-per-thread, LangSmith — untouched.

**Classification.** Tweak — additive state channel + frontend components; existing flows unchanged.

**Deferred.** Live token-by-token streaming inside running subagent cards (would require subgraph-namespaced `messages-tuple` filtering on the frontend). Current behavior: subagent transcript appears the moment the subagent finishes; before that, the card shows a "thinking…" shimmer.

### 2026-05-21 — v1.5 Sharper Orchestration (three PRs)

**Change.** Three additive features shipped together as the v1.5 phase ("Path A — Sharper Orchestration"):

**PR 1: Inline Test panel (`POST /agents/test`).** New route in `backend/src/harness/control_plane/agents.py` accepts a full agent config payload (`provider`, `model`, `model_params`, `system_prompt`, `message`, optional `agent_id` to layer in saved attachments). Builds the deepagent transiently via `subagent_factory.build_transient` (wraps `_compile`, no cache, no DB write, `require_tool_approval=False`). 60-second wall-clock timeout via `asyncio.wait_for`; `init_chat_model` `ValueError`s mapped to 400. Frontend mounts a collapsible `TestPanel.tsx` at the bottom of `AgentForm.tsx` reading current form state — iterate without leaving the page.

**PR 2: User-configurable sub-sub-agents.** New `agent_sub_subagents` table (migration `002_sub_subagents.sql`), PK `(agent_id, name)`, tools stored as JSONB list of builtin `REGISTRY` names, ON DELETE CASCADE to parent. CRUD endpoints under `/agents/{id}/sub-subagents` — every mutation bumps `agent_configs.version` and calls `invalidate_subagent` (matches how `agent_skills`/`agent_mcp_servers` already behave, so lock-config-per-thread treats sub-sub-agent edits as behaviour-affecting). `subagent_factory._compile` injection point now merges `default_subagents()` + DB-loaded user entries via `_merge_sub_subagents`; user names override defaults on collision (warning emitted). Frontend adds a `"sub-agents"` tab and `SubSubagents.tsx` editor with a builtin-tool multi-picker. Tool scope = builtins only for v1.5; MCP/skill scoping deferred.

**PR 3: Typed inter-stage data channel.** `_SupervisorState` gains `stage_outputs: Annotated[dict[int, list[dict]], _merge_stage_outputs]`. `TaskSpecLLM` gains `depends_on_stages: list[int]`. Router prompt rewritten: rule 4 and the recipe→fitness example now tell the LLM to declare `depends_on_stages` instead of inlining the expected output. `fan_out` in `supervisor.py` reads `state["stage_outputs"]`, filters entries to the current plan's `call_id` set (so prior-turn outputs don't leak into a new-turn dispatch), then splices upstream content into the dispatched `task` body via `_splice_dependencies` (8 KB per-stage cap, `[truncated]` marker, `### <agent>` section headers, "no output" placeholder for empty stages). `run_subagent_node` writes `{stage: [{agent_name, call_id, content}]}` into `stage_outputs` alongside its existing `stage_results` write. `depends_on_stages` indices are clamped to `0 ≤ d < current_stage`; invalid ones logged and dropped (no regression vs v1.1 behaviour). Supervisor tags + metadata bumped from `supervisor:v1.1` → `supervisor:v1.5`.

**Why.** Closing the three usability gaps left by v1.3:

1. *Stage B was reading the router's expectation of stage A's output, not A's actual reply.* Documented limitation in `router_prompt.py:11` and the original `DEFERRED.md` entry. Brittle past 2 stages, drifts as A's behaviour diverges from the router's mental model. PR 3 fixes this with server-side splicing of real upstream content.
2. *Every deepagent got the same two fixed helpers* (`research-agent`, `summarizer`). Single biggest ceiling on subagent depth. PR 2 makes sub-sub-agents user-configurable per parent.
3. *Iterating on a system prompt required save → switch tab → test → switch back.* PR 1 collapses that loop to a panel below the form.

**Impact.**

- `backend/src/harness/models.py` — adds `TestAgentRequest`, `SubSubagentCreate`, `SubSubagentPatch`, `SubSubagent`. `SupervisorState` doc updated to mention `stage_outputs`.
- `backend/src/harness/subagent_factory.py` — `hydrate_for_test`, `build_transient`, `_merge_sub_subagents` added. `_load_agent_full` SELECTs `agent_sub_subagents` rows. `_compile` passes merged subagents to `create_deep_agent`.
- `backend/src/harness/control_plane/agents.py` — `test_agent` handler, four sub-sub-agent handlers, helper `_bump_agent_version_if_exists`. Routes registered (note: `/agents/test` placed before `/agents/{id}` so the literal route wins).
- `backend/src/harness/router_prompt.py` — `TaskSpecLLM.depends_on_stages` field added; prompt rule 4 + dependent-stages example rewritten; "intentionally deferred" comment removed.
- `backend/src/harness/supervisor.py` — `_merge_stage_outputs`, `_splice_dependencies`, `_DEP_SPLICE_CAP`. `_SupervisorState` gains `stage_outputs`. `fan_out` and `run_subagent_node` updated. Tags/metadata bumped to v1.5.
- `backend/migrations/002_sub_subagents.sql` — new.
- `backend/tests/test_routes.py` — `test_test_agent_validates_payload`, `test_test_agent_returns_final_message` (monkeypatches `build_transient` for happy-path without an API key), `test_sub_subagent_crud_bumps_version`.
- `backend/tests/test_supervisor_query.py` — 5 new tests covering `_splice_dependencies` (happy path, empty stage, parallel agents, truncation) and `_merge_stage_outputs`.
- `frontend/components/agent-form/TestPanel.tsx` — new.
- `frontend/components/agent-form/SubSubagents.tsx` — new.
- `frontend/components/agent-form/AgentForm.tsx` — mounts `<TestPanel />` below the form.
- `frontend/app/agents/[id]/page.tsx` — adds `"sub-agents"` tab between `"tools"` and `"history"`.
- `frontend/lib/control-plane.ts` — `testAgent`, `listSubSubagents`, `createSubSubagent`, `updateSubSubagent`, `deleteSubSubagent`.

HITL, PostgresSaver-backed checkpointing, lock-config-per-thread snapshot, LangSmith per-agent tagging — untouched.

**Classification.** Tweak — three independent additive features, no topology change, no migrations on existing tables, no breaking API change.

**Deferred (still).** Strict lock-config history table (`agent_config_versions`), HITL via `HumanInTheLoopMiddleware`, semantic-search-then-delegate routing, `@agent-name` direct addressing, reasoning-stream surfacing. See `DEFERRED.md`.

### 2026-05-23 — Supervisor v1.6: Ask-User HITL via builtin tool

**Change.** Every subagent now gets a builtin `ask_user(question, options, allow_other, multi_select, rationale)` tool by default (`agent_configs.ask_user_enabled BOOLEAN NOT NULL DEFAULT TRUE` — migration `003_ask_user.sql`). The tool calls `langgraph.types.interrupt(...)` with `{type: "ask_user", request_id, agent, agent_id, question, options[], allow_other, multi_select, rationale}`; the frontend renders this as chip-style UI; the resume payload (`{selected[], other?}` or `{selected: ["__skip__"]}`) is rendered to a natural-language ToolMessage before the LLM sees it.

Three commitments enforce "ask sparingly":
1. Tool description teaches restraint ("use only when missing info would meaningfully change your answer", "never bundle multiple questions").
2. An instruction block (`INSTRUCTION_BLOCK` in `backend/src/harness/tools/ask_user.py`) is appended to the subagent's system prompt when the tool is enabled — teaches *when* and *when not* to ask.
3. Hard cap of `ASK_USER_HARD_CAP = 3` distinct asks per dispatch. Distinctness is hashed from the args so LangGraph's checkpoint replay (which re-runs the function after `interrupt(...)` returns) doesn't double-count. Past the cap, the tool short-circuits with a directive to answer.

**Why.** Subagents that needed user context were dumping it as a wall of free-text questions in the final answer (e.g. movie-recommender's "tell me 3 movies you've loved, also genres you avoid, also languages, also...") — high friction, bad signal. The chat surface already has HITL machinery for `tool_approval`; reusing it with a different payload variant gives structured elicitation with no new runtime primitive. The instruction block makes future agents inherit the strategy by default — users don't have to teach every new agent to ask intelligently.

**Impact.**

- `backend/migrations/003_ask_user.sql` — additive column on `agent_configs`.
- `backend/src/harness/tools/ask_user.py` — new module: tool factory, validation, normalisation, decision rendering, replay-safe counter, contextvars binding (per-dispatch identifiers), live custom events.
- `backend/src/harness/subagent_factory.py` — injects the tool when `ask_user_enabled`; appends `INSTRUCTION_BLOCK` to system prompt; `_load_agent_full` SELECT includes the new column.
- `backend/src/harness/subagent_dispatch.py` — wraps the astream loop in `ask_user_context(call_id, agent_name, agent_id)` so the tool reads consistent dispatch identifiers across the interrupt/resume boundary.
- `backend/src/harness/control_plane/agents.py` — pass-through in `create_agent` INSERT + `test_agent` catches `GraphInterrupt` and returns `{kind: "ask_user", payload, elapsed_ms}` so the Test panel can preview the chips. Response shape changed from `{content, elapsed_ms}` to a discriminated union `{kind: "content" | "ask_user" | "interrupt", …}`.
- `backend/src/harness/models.py` — `AgentConfig` / `AgentConfigCreate` / `AgentConfigUpdate` gain `ask_user_enabled`; new `ActivityEventAskedUser` TypedDict.
- `backend/tests/test_ask_user.py` — 17 tests covering validation, normalisation, decision rendering, replay-safe hard cap, contextvars cleanup.
- `frontend/components/chat/AskUserCard.tsx` — new: chips (single + multi-select), "Other"-inline-expands-to-input, "Skip" ghost button, read-only `preview` mode for the Test panel.
- `frontend/components/chat/Chat.tsx` — discriminated dispatch on `payload.type`: `tool_approval` → `HitlApprovalCard`, `ask_user` → `AskUserCard`. `interruptPending` gates composer + bubble edit + empty/initial states for either variant.
- `frontend/components/agent-form/AgentForm.tsx` — new "Allow clarifying questions" toggle (default on).
- `frontend/components/agent-form/TestPanel.tsx` — renders `AskUserCard preview` for `kind:"ask_user"` responses.
- `frontend/lib/control-plane.ts` — `Agent.ask_user_enabled` field; `TestAgentResponse` becomes a discriminated union; new `AskUserPayload` / `AskUserOption` types.
- `docs/adr/0007-ask-user-hitl-via-builtin-tool.md` — full ADR.
- `CONTEXT.md` — "Ask-User card" terminology + design rule.

Locked invariants preserved: shared `PostgresSaver`, supervisor `messages` channel narrating only Human/AI(final), lock-config-per-thread snapshot, ADR-0009 panel-narrates-how-not-what, ADR-0005 per-turn supervisor state. HITL for `tool_approval` is untouched.

**Classification.** Tweak — one additive column, one additive builtin tool, one additive frontend card, one toggle. No topology change, no migrations on existing tables, no breaking API change except the Test panel response shape (consumed only by `TestPanel.tsx` and `test_routes.py`, both updated).

**Deferred (still relevant).** Test-panel cannot exercise multi-turn ask flows (it's one-shot — preview only). Question-history rendering inside `SubagentCard` (the ask shows up as a tool chip via the existing transcript projection, but a richer "Q: ... A: ..." block on cold load is not implemented). LangSmith-driven cadence eval (track how often the hard cap fires) is not yet a dashboard. See `DEFERRED.md`.


### 2026-05-23 — Long-term memory: standalone MCP server (Steps 1 / 2 / 6)

**Change.** Long-term memory — an explicit v1.0 non-goal — shipped as a new standalone service `apps/memory-server/` (FastMCP + Starlette, `:8765`, streamable-HTTP `/mcp`, bearer auth), NOT an embedded LangGraph `Store`. It owns a separate logical database (`memory`, on the shared `pgvector/pgvector:pg16` Postgres) with `semantic_facts` (Tier 2: user-global + agent-scoped durable facts, `confidence`, `source` cursor, `superseded_by`) and `document_interactions` (Tier 3: episodic doc events + like/dislike + `VECTOR(1536)` embeddings, ivfflat cosine index). Tools: `recall_user_facts`, `record_document_interaction`, `update_document_feedback`, `recall_recent_documents`, `recall_similar_documents`, `extract_now`; resource `memory://user/profile`. An in-process extractor (Step 6) runs OpenAI structured-output (`gpt-4o-mini` default) with pre-LLM guards (≥2 new msgs, ≥1 user msg, 30s/thread rate limit) and source-cursor idempotency, applying strictly-higher-confidence supersession.

**Why.** Memory is reusable across MCP clients (harness, Claude Desktop, Inspector), has its own dependency set (OpenAI embeddings/extraction, pgvector) and failure domain, and must fail soft so a memory outage never breaks a chat turn. The MCP boundary makes the harness depend on a protocol, not a library.

**Impact.**
- New app `apps/memory-server/` (`server.py`, `tools.py`, `resources.py`, `storage/{semantic,episodic}.py`, `extractor/{runner,llm,prompts}.py`, `embeddings.py`, `auth.py`, `db.py`, `config.py`, `migrate.py`, `seed.py`); migrations `001_semantic_store`, `002_document_interactions`, `003_superseded_by`; `scripts/verify.py` (`--step6` DoD gate).
- New harness module `backend/src/harness/memory_client.py` — MCP client: `get_user_profile_block` (recall, 60s TTL cache, fail-soft) + `trigger_extract` (fire-and-forget post-turn).
- `supervisor.py` — `chitchat` splices the profile block into its system prompt; both `chitchat` and `emit_final` schedule `_schedule_post_turn_extract` (fire-and-forget `asyncio` task).
- `config.py` — `MEMORY_SERVER_URL`, `MEMORY_SERVER_BEARER_TOKEN`. `docker-compose.yml` — new `memory-server` service + `redis`; `ops/postgres/postgres-init.sh` creates the `memory` db.
- ADRs `0001`, `0002`, `0003`, `0004`, `0006`; `docs/plans/memory-architecture-plan.md`.

**Classification.** Addition — a new standalone service behind an MCP boundary. Additive to the harness (one client module + two call sites); no change to the supervisor topology, checkpointing, or HITL.

**Deferred.** Step 5 — in-chat document-upload + feedback-chip UI (ADR-0006). The Tier-3 tools remain reachable from any MCP client meanwhile. See `DEFERRED.md`.

### 2026-05-23 — Ask-User v1.7: batched asks (ADR-0008)

**Change.** The Ask-User tool (v1.6) went from one question per `interrupt(...)` to a **batch of 1–3 chip-shaped questions per call**: `ask_user(questions[], rationale)`. `ASK_USER_BATCH_CAP = 1` batch per dispatch (same total 3-question budget as v1.6, collapsed from up to 3 sequential interrupts into one round-trip). Resume payload is position-matched (`{answers: [{selected, other?}, ...]}`); per-question Skip with a global Submit gated on all-questions-touched; whole-batch validation rejects before the cap counter ticks. Activity events emit one row per batch.

**Why.** Asking three things across three sequential interrupts is three UI round-trips for one decision. A batch is permitted only when every question is chip-shaped, independent, and feeds the same downstream decision — keeping the "ask sparingly" discipline while removing needless turns.

**Impact.**
- `backend/src/harness/tools/ask_user.py` — `questions[]` schema (1 ≤ len ≤ 3), batch cap, replay-safe counter.
- `frontend/components/chat/AskUserCard.tsx` — dual V1/V2 type guards (`isAskUserV1` / `isAskUserV2`) with a defensive shape-mismatch notice; per-question sub-cards; global Submit / per-question Skip.
- `CONTEXT.md` "Ask-User card" terminology + design rules; movie-recommender SKILL.md cold-start migrated to one prose ask + one batched `ask_user`.
- ADR `0008`.

**Classification.** Tweak — payload shape change on one tool + one card; no topology change.

> **On version numbers:** the in-code supervisor graph tag stays `supervisor_version: "1.5"`. Ask-User v1.6/v1.7 were additive tool + column changes, not graph changes, so they did not bump the graph tag. "Harness v1.7" (used across the docs) counts shipped feature phases; the `1.5` you will find in `supervisor.py` is the graph-topology version. They are not in conflict.

### 2026-06-06 — Router fix: preference-refinement routes to the owning specialist

**Change.** A turn that refines, recalibrates, or re-asks a specialist's prior work now routes back to that **same specialist** (where the Ask-User card lives), not to the supervisor's `chitchat` path. The router reads conversation history to identify which specialist owned the prior work.

**Why.** Elicitation is subagent-only; the supervisor's chitchat path cannot render chips and must never emit a wall of clarifying questions. Routing a "refine my recommendations" turn to chitchat reproduced exactly the question-wall failure mode ADR-0007/ADR-0008 exist to prevent. See `CONTEXT.md` "Ask-User card" design rule.

**Impact.** `backend/src/harness/router_prompt.py` (routing rules) + `supervisor.py` router node.

**Classification.** Tweak — routing-rule change; no schema or topology change.

### 2026-06-07 — Smooth first-install experience

**Change.** Four additive pieces that close the gap between `git clone` and a working chat:

1. **First-boot agent autoseed.** On backend boot, if the owner has zero agents *and* a cloud provider key (anthropic/openai/google) is set, one general-purpose `assistant` agent is seeded so `/chat` works on the first message. Gated by `HARNESS_AUTOSEED_AGENT_IF_EMPTY` (default `true`); idempotent; wrapped so a seeding failure can never take down the backend (migrations + checkpointer remain the only critical-path boot steps).
2. **Frontend onboarding gate.** The empty-chat hero now resolves agents + providers and shows one of three states: *no cloud provider* → "add a key in `.env`"; *provider but no agents* → "create your first agent" CTA; *has agents* → the original aspirational suggestions. Holds render until data resolves so the hero never flashes before swapping.
3. **`ops/setup.sh` (`make setup`).** Interactive bootstrap: checks Docker, scaffolds `.env` from the template, prompts for keys (LangSmith required; provider recommended), generates a random `MEMORY_SERVER_BEARER_TOKEN`, offers to launch. Idempotent — keeps already-set values.
4. **`ops/doctor.sh` (`make doctor`).** Preflight: Docker daemon, `docker compose`, `.env` + required keys, host-port availability (3000/2024/5432/8765, distinguishing our own running containers from foreign processes), Ollama reachability. Exit non-zero on hard failures.

**Why.** A fresh install landed on `/chat` with an empty registry and an aspirational hero advertising capabilities that didn't exist — the supervisor had nothing to route to, and nothing told the user they had to create an agent first. The mandatory `LANGSMITH_API_KEY` and unguided `.env` editing surfaced only as late boot failures.

**Key decision — "usable provider" excludes Ollama, defined once across slices 1 + 2.** `/providers` reports Ollama as always-configured, but boot can't verify a local model is pulled. So autoseed never seeds an Ollama agent (would recreate the broken-default cliff), and the gate's "add a key" card uses the same exclusion. An Ollama-only install is steered to create the agent manually and pick Ollama in the form. Verified live: the seed description ("owns any substantive request no other specialist handles…") makes the router *delegate* "explain DNS" / "write a function" to `assistant` while keeping "hi" / "thanks" as chitchat — confirming the seed actually buys a working first turn, not just a row in the table.

**Impact.**

- `backend/src/harness/seed.py` — new: `autoseed_default_agent(owner_id)` + `_pick_configured_provider()`. Defensively upserts the `users` row so the `agent_configs.owner_id` FK holds for non-`me` owners.
- `backend/src/harness/config.py` — `Settings.autoseed_agent_if_empty` from `HARNESS_AUTOSEED_AGENT_IF_EMPTY`.
- `backend/src/harness/control_plane/app.py` — lifespan calls autoseed after `get_checkpointer()`, wrapped in try/except (never fatal).
- `backend/tests/test_seed.py` — provider-pick (incl. Ollama-exclusion) + insert/skip-when-exists/skip-without-provider.
- `frontend/components/chat/ChatEmptyState.tsx` — new: three-way empty-state decision. `Chat.tsx` swaps inline `EmptyHero` for it. `globals.css` — onboarding-card styles.
- `ops/setup.sh`, `ops/doctor.sh`, `Makefile` — new. `.env.example` — documents the autoseed flag. `README.md` — `make setup`/`make doctor` quick-start + autoseed first-run flow.

**Classification.** Tweak — one new boot-time convenience behavior + one env var, additive scripts/docs, one frontend component swap. No schema change, no topology change, no API change. LangSmith remains a hard runtime dependency (deliberately deferred — see `DEFERRED.md`).

**Deferred (still relevant).** Making LangSmith optional for a true offline-local boot. Autoseed picks a fixed mini-class model per provider — no UI to choose the seed model.
