# Personal Agent Harness — Architecture

**Status:** v1.0 design locked; **shipped through v1.2** (Router-Plan-Dispatch supervisor + Activity Timeline) on branch `build-v0.3`. Subsequent design changes are tracked in the **Design changelog** at the bottom of this file.
**Audience:** future you, future Claude, any engineer joining the project.
**Companion docs:** `CLAUDE.md` (terse facts + conventions), `DEFERRED.md` (postponed scope), `README.md` (current status + next-phase summary).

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
- Long-term semantic / episodic memory layer (raw conversation persistence only)
- Per-step subagent time travel (supervisor message-boundary only)
- User-configurable sub-sub-agents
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

    subgraph "Backend (single Docker container)"
      LGS["LangGraph Server<br/>• supervisor + subagent runtime<br/>• custom HTTP routes for /agents, /skills, /mcps, /threads"]
      FS["data/skills/me/...<br/>(SKILL.md folders + assets)"]
    end

    subgraph "Data"
      PG[("PostgreSQL 16<br/>• checkpoints (PostgresSaver-managed)<br/>• agent_configs, skills, agent_skills, agent_mcp_servers, agent_builtin_tools<br/>• users (1 row), subscriptions (empty in v1)<br/>• user_supervisor_settings")]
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
    UI -->|"REST: /agents, /skills, /mcps"| LGS
    LGS --> OAI
    LGS --> ANT
    LGS --> GOO
    LGS --> OLL
    LGS -->|"tool calls"| MCP
    LGS -.->|traces| LS
    LGS <--> PG
    LGS <--> FS
```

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

Yellow = supervisor (plain react). Blue = user-created deep-agents. **Crucially, supervisor and all subagents share one `PostgresSaver` instance** — that's what makes HITL interrupts unwind cleanly across the boundary.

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

## Component selection

| Subsystem | Choice | Why this | Rejected | Why not |
|---|---|---|---|---|
| Top-level orchestration | Supervisor (`langchain.agents.create_agent`) over N subagents | Multi-agent routing with native parallel/sequential tool calls | Single configurable graph | Doesn't compose; each agent isolated and weaker |
| User-agent runtime | `create_deep_agent` | Planning + VFS + sub-agent delegation built-in | bare `create_agent` | No planning, no scratch space — too weak for project-shaped tasks |
| LLM abstraction | `init_chat_model` | Unified API for all four providers | Direct SDKs | 4× the code, 4× the divergent APIs |
| Subagent invocation | Compiled subagent graph wrapped as `transfer_to_*` tool | Cleanest LangGraph pattern; both ends share checkpointer; HITL bubbles correctly | `langgraph-supervisor` library | Younger API, deepagent worker support uncertain — wrap manually |
| Checkpointer | `PostgresSaver` | Production-grade, gives time-travel and persistence for free | `MemorySaver` | Loses everything on restart |
| Cross-thread memory (deferred) | LangGraph `Store` (Postgres-backed) | Future hook for the real persistence layer | Bolt-on now | Premature for v1 |
| Tools — MCP | `MultiServerMCPClient` from `langchain-mcp-adapters` | Per-agent MCP server list, one client | Custom MCP plumbing | Reinventing |
| Tools — builtin | LangChain community tools registered by name | Frontend toggles by name, backend resolves to instance | Hard-coded list per agent | Doesn't scale |
| Subagent registry build | Naive list-all (all owned/subscribed agents become tools) | Fine for ≤10 agents, simplest path to v1 | Semantic-search-then-delegate | Overkill for v1 (deferred to v1.5) |
| Sub-sub-agents | Fixed defaults (`research-agent`, `summarizer`) | Simple, useful, no UX rabbit hole | User-configurable | Deferred to v1.5 |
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

Locked invariants preserved: shared `PostgresSaver`, supervisor `messages` channel narrating only Human/AI(final), lock-config-per-thread snapshot, ADR-0001 panel-narrates-how-not-what, ADR-0005 per-turn supervisor state. HITL for `tool_approval` is untouched.

**Classification.** Tweak — one additive column, one additive builtin tool, one additive frontend card, one toggle. No topology change, no migrations on existing tables, no breaking API change except the Test panel response shape (consumed only by `TestPanel.tsx` and `test_routes.py`, both updated).

**Deferred (still relevant).** Test-panel cannot exercise multi-turn ask flows (it's one-shot — preview only). Question-history rendering inside `SubagentCard` (the ask shows up as a tool chip via the existing transcript projection, but a richer "Q: ... A: ..." block on cold load is not implemented). LangSmith-driven cadence eval (track how often the hard cap fires) is not yet a dashboard. See `DEFERRED.md`.

### 2026-07-02 — Supervisor v1.7: Batched Ask-User (1–3 questions per call)

**Change.** `ask_user` takes a **batch of 1–3 chip-shaped questions** in one call — `ask_user(questions[1-3], rationale)` — emitted as a single `interrupt(...)` and rendered as one card with N stacked question groups and one global Submit. Resume returns position-matched answers in one payload (`{answers: [{selected[], other?}, ...]}`). A length-1 batch is the old card. `ASK_USER_BATCH_CAP = 1` distinct batch per dispatch replaces the per-question counter; the total question budget per dispatch (≤3) is unchanged. Full contracts in [ADR-0008](docs/adr/0008-ask-user-batched-asks.md).

**Why.** The v1.6 single-question rule ("never bundle") collided with real elicitation flows: the movie-recommender cold-start needs three chip-shaped answers, and three sequential interrupts feel interrogative — so the skill documented the prose workaround ("ask them as a single message"), which directly contradicted the tool's instruction block. Faced with the conflict, the model chose prose and never called the tool. Batching removes the conflict without re-opening the wall-of-questions hole (schema cap at 3, one batch per dispatch, open-ended questions still prose-only).

**Impact.**

- `backend/src/harness/tools/ask_user.py` — batched `_AskUserArgs` (`QuestionSpec`/`OptionSpec`), whole-batch validation with position-prefixed errors (runs before hash/counter so rejects don't consume budget), emit-order batch hashing for the replay-safe `request_id`, `_render_decision` over `answers[]` (multi-line "User answers:" tool result), `INSTRUCTION_BLOCK` rewritten to the batch-only-when-correct rules, LangSmith observability fields (`batch_size`, `had_other_enabled`, `had_multi_select`).
- `backend/src/harness/models.py` — `ActivityEventAskedUser` carries `questions[]`/`answers[]` (new `AskedQuestion`/`AnswerEntry` TypedDicts); top-level `question`/`options`/`allow_other`/`multi_select`/`selected`/`other_text` removed. One event per batch.
- `backend/tests/test_ask_user.py` — rewritten to batch shape (24 tests). `backend/tests/test_routes.py` — new integration test: `POST /agents/test` catches `GraphInterrupt` and surfaces the batched payload.
- `frontend/components/chat/AskUserCard.tsx` — multi-question renderer: per-question state machine (`untouched | selected | other | skip`), per-question Skip ghost, global Submit disabled until every question is answered or skipped (label flips to "Answer all questions (N of M)"). Length-1 batches render identically to the v1.6 card (single-select chip pick auto-submits).
- `frontend/components/chat/Chat.tsx` — type guard split into batched (`questions[]`) vs legacy (`question`) shapes; a legacy-shaped payload (backend older than the bundle) renders an inline restart-required card in the AskUser slot with the composer gated, instead of silently not mounting.
- `frontend/lib/control-plane.ts` — `AskUserPayload` becomes the batched shape (+ `AskUserQuestion`); Test-panel preview flows through the same card component unchanged.
- `backend/data/skills/me/<movie>/SKILL.md` — cold-start rewritten: one 3-question `ask_user` batch (avoid-genres, languages, stretch tolerance) + a prose line for loved-titles. The "ask as a single message" workaround is gone; skill version bumped to 1.1.0.
- `DEFERRED.md` — v1.7 shipped row; new "Horizontal Scale" section (skills → object storage, cross-replica cache invalidation) from the 2026-07-02 scalability review.

Locked invariants preserved: shared `PostgresSaver`, interrupt/resume as the only HITL primitive, lock-config-per-thread (tool-shape change — no agent column, no version cascade), sub-sub-agents still excluded from `ask_user`, supervisor `messages` channel narrating only Human/AI(final).

**Classification.** Tweak — tool-schema + payload-contract change behind the same tool name and interrupt type. No DB migration, no topology change. Wire-protocol break between chat UI and harness backend is absorbed by shipping both sides together + the legacy-shape fallback card.

**Deferred (still relevant).** Question-history Q&A block in `SubagentCard`, multi-turn ask flow in the Test panel, LangSmith ask-cadence eval — see `DEFERRED.md` v1.7 section.

### 2026-07-10 — Agent publication lifecycle and routing preview

**Change.** Agent configurations now move through an explicit draft → publish
lifecycle. Migration `004_agent_publication.sql` adds `publication_state`,
`published_version`, `published_at`, and a structured `routing_profile`.
New agents are drafts; edits and attachment changes increment `version`, mark
the agent draft, and invalidate both worker and Supervisor caches. The
Supervisor catalog and the new `POST /routing/preview` endpoint select only
published, enabled agents. The agent builder exposes routing metadata,
publish/unpublish controls, and a dry-run routing preview.

**Change.** Subagent dispatch now has a 180-second wall-clock budget. Provider
errors and timeouts are represented as failed specialist results so sibling
dispatches can complete. HITL `GraphInterrupt` control flow still bubbles
unchanged, and `emit_final` remains a non-LLM verbatim passthrough.

**Why.** A saved but incomplete agent must not silently become production
routable, and one stalled provider should not erase useful parallel work. The
full decision record is [ADR-0009](docs/adr/0009-agent-publication-and-routing-catalog.md).

**Classification.** Refactor — additive control-plane fields/routes and cache
invalidation; no change to Router–Plan–Dispatch topology or HITL protocol.

**Deferred.** Immutable `agent_config_versions` history and strict historical
replay remain deferred; `version` currently protects cache correctness and
publication rollout only.

### 2026-07-10 — Ask-User clarification channel enforcement

**Change.** The shared Ask-User policy and tool description make the
interaction channel explicit: when a subagent needs a user answer to
continue, it must call `ask_user`; it may not put a clarifying question in an
ordinary assistant response. For an open-ended information need, the agent
either asks an adjacent chip-shaped question with `allow_other=true`, or
proceeds with a clearly stated assumption.

**Why.** The v1.7 prompt simultaneously encouraged card usage and authorised
open-ended questions in prose. Models could therefore satisfy a clarification
need without invoking the HITL tool, causing the card to be skipped even when
`ask_user_enabled` was true. The new answer-or-interrupt rule removes that
competing output path while preserving the existing restraint and batch caps.

**Classification.** Tweak — prompt policy and regression tests only. No graph
topology, database schema, interrupt payload, resume contract, or frontend card
change.

### 2026-07-10 — Database-owned runtime prompt templates

**Change.** Runtime LLM instructions are now owned by PostgreSQL rather than
Python constants. Migration `005_prompt_templates.sql` seeds a versioned
template registry for router policy, chitchat behavior, Ask-User policy and
tool guidance, and the fixed research/summarizer helper agents. The runtime
loads those templates at graph build time and fails closed if a required row is
missing. `GET /settings/prompt-templates` lists the templates; `PATCH
/settings/prompt-templates/{key}` updates one, increments its version, retains
the prior version, and invalidates supervisor and worker graph caches.

**Why.** Prompt and policy edits are operational configuration, not application
deployments. Keeping them in DB allows the harness to pick up a policy change
on the next graph build without rebuilding its Docker image, while migrations
provide reproducible initial content for a new database.

**Classification.** Rebuild — prompt ownership moves from code to the control
plane. Tool implementations, schemas, interrupt payloads, and agent-authored
system prompts remain unchanged.
