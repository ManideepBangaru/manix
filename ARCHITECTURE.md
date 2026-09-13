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

The four hardest requirements — multi-turn state, HITL interrupts, conversation forking, durable persistence — reduce to four LangGraph primitives: `StateGraph`, `interrupt()`, `aget_state_history` + checkpoint-id replay, and `PostgresSaver`. Building any one of these on top of raw provider SDKs is months of work and a permanent maintenance cost. `init_chat_model` covers all four target providers with one API — wrapped by `harness.model_registry`, which resolves provider, decrypted key, and transport from the `models` table (ADR-0009) — so provider switching really is a DB column rather than a switch statement.

For each user-created agent we want **planning, scratch space, and sub-task delegation** — that's exactly what `deepagents` adds on top of LangChain's agent runtime: `write_todos` planning, virtual filesystem (`ls`/`read`/`write`/`edit`), and `task` for spawning sub-sub-agents. Building any of those independently is non-trivial.

The supervisor stays a plain `langchain.agents.create_agent` (the LangChain v1 successor to `langgraph.prebuilt.create_react_agent`). It's a router, not a worker. Heavy planning at the supervisor level would slow every interaction and duplicate what subagents already do.

The only non-LangChain piece is the **control plane** (CRUD on agents, skills, MCP configs). That's plain HTTP — no LangChain primitive applies. It's mounted as custom HTTP routes inside LangGraph Server via `langgraph.json`'s `http` field, so we ship one service, not two.

---

## System context

```mermaid
graph TB
    User[Owner — solo for v1]

    subgraph Browser
      UI["NextJS App Router<br/>chat (from scratch) + admin (CRUD)"]
    end

    subgraph "Backend (single Docker container)"
      LGS["LangGraph Server<br/>• supervisor + subagent runtime<br/>• custom HTTP routes for /agents, /skills, /models, /mcps, /threads"]
    end

    subgraph "Data"
      PG[("PostgreSQL 16<br/>• checkpoints (PostgresSaver-managed)<br/>• agent_configs, skills, skill_assets, agent_skills, agent_mcp_servers, agent_builtin_tools<br/>• models (encrypted keys), app_settings<br/>• users (1 row), subscriptions (empty in v1)<br/>• user_supervisor_settings")]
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

> **History.** v1.0 built the supervisor as a plain `create_agent` ReAct loop
> with subagents wrapped as `transfer_to_<name>(task)` tools. **v1.1 replaced
> this** with the explicit router-plan-dispatch graph below and direct
> `invoke_subagent` dispatch — see the [Design changelog](#2026-05-12--supervisor-v11-router-plan-dispatch)
> for why (the ReAct loop re-polished specialist answers, and the plan wasn't
> inspectable). `subagent_as_tool.py` no longer exists.

```mermaid
graph TB
    User([User])

    subgraph SUPG["User's Supervisor — explicit StateGraph (one per user)"]
        R["router<br/>structured PlanLLM<br/>stages: list[list[TaskSpec]]"]
        CC["chitchat<br/>(no specialist needed)"]
        SR["stage_runner<br/>fan out one stage via Send<br/>splice upstream stage_outputs"]
        RS["run_subagent ×N<br/>invoke_subagent()<br/>checkpoint_ns = sub:name:call_id"]
        CS["collect_stage"]
        EF["emit_final<br/>NON-LLM — verbatim<br/>the only path to the user"]
    end

    subgraph "User-created subagents (deep-agents)"
        DA1["movie-recommender<br/>create_deep_agent<br/>model + tools + MCPs + skills"]
        DA2["fitness-coach<br/>create_deep_agent<br/>model + tools + MCPs + skills"]
        DA3["..."]
    end

    subgraph "Sub-sub-agents (defaults + user-configured since v1.5)"
        SSA1["research-agent"]
        SSA2["summarizer"]
        SSA3["user-defined ..."]
    end

    subgraph "External"
        LLMs["OpenAI / Anthropic /<br/>Google / Ollama<br/>(resolved via model_registry)"]
        MCPs["MCP servers<br/>(per subagent)"]
        MEM["memory-server<br/>(MCP, own DB)"]
    end

    PG[("Postgres<br/>SHARED AsyncPostgresSaver<br/>+ control-plane tables")]

    User -->|"chat message"| R
    R -->|"no specialist"| CC
    R -->|"plan"| SR
    SR -->|"Send ×N (parallel within stage)"| RS
    RS --> CS
    CS -->|"next stage"| SR
    CS -->|"plan exhausted"| EF
    CC --> User
    EF -->|"answer"| User

    RS --> DA1
    RS --> DA2
    RS --> DA3

    DA1 -->|"task('research X')"| SSA1
    DA1 -->|"task('summarize Y')"| SSA2
    DA2 -.-> SSA1
    DA2 -.-> SSA3

    DA1 --> LLMs
    DA2 --> LLMs
    DA1 --> MCPs
    DA2 --> MCPs
    R -.->|"reads user facts"| MEM

    R -.->|checkpoint| PG
    RS -.->|checkpoint| PG
    DA1 -.->|"checkpoint (sub: ns)"| PG
    DA2 -.->|"checkpoint (sub: ns)"| PG

    style R fill:#fef3c7,stroke:#d97706,color:#000
    style CC fill:#fef3c7,stroke:#d97706,color:#000
    style SR fill:#fef3c7,stroke:#d97706,color:#000
    style RS fill:#fef3c7,stroke:#d97706,color:#000
    style CS fill:#fef3c7,stroke:#d97706,color:#000
    style EF fill:#fef3c7,stroke:#d97706,color:#000
    style DA1 fill:#dbeafe,stroke:#2563eb,color:#000
    style DA2 fill:#dbeafe,stroke:#2563eb,color:#000
    style DA3 fill:#dbeafe,stroke:#2563eb,color:#000
```

Yellow = supervisor graph nodes. Blue = user-created deep-agents.

Three properties carry most of the design weight:

- **Supervisor and all subagents share one checkpointer** — that's what lets HITL
  interrupts unwind cleanly across the boundary, and what the interrupt bridge
  (ADR-0012) relies on to find a paused subagent again. **The Agent Server
  provides it**, injecting its own saver into the factory graph on every run;
  the harness compiles with `checkpointer=None` ("inherit") and no longer owns a
  pool of its own. The invariant is unchanged — only its owner is.
- **Each subagent run is isolated under `checkpoint_ns = sub:<name>:<call_id>`**,
  where `call_id` is sealed deterministically into the plan. Two parallel runs of
  the same agent never collide.
- **`emit_final` is non-LLM and the sole path to the user.** Single subagent →
  passthrough; multiple → `## <name>` sections, no paraphrasing. The supervisor
  never rewrites a specialist's answer.

---

## Inside one subagent

```mermaid
graph TB
    subgraph "One user-created subagent (e.g. 'Fitness Coach')"
        DA["deepagent core<br/>(react loop wrapping create_agent)"]
        Plan["write_todos<br/>(planning tool — built in)"]
        FS["virtual filesystem<br/>ls / read_file / write_file / edit_file<br/>(state-backed — survives across turns within thread)"]
        SubAg["task tool<br/>(spawn sub-sub-agents:<br/>defaults + user-configured)"]
        Ask["ask_user tool<br/>(1–3 chip questions, interrupt-backed)"]
        UserCfg["per-agent user config:<br/>system prompt<br/>skills (always-loaded + discoverable)<br/>MCP servers<br/>builtin tools<br/>sub-sub-agents<br/>provider + model"]
        Model["LLM via model_registry<br/>(models table → provider + decrypted key)"]
    end

    DA --- Plan
    DA --- FS
    DA --- SubAg
    DA --- Ask
    DA --- UserCfg
    DA --- Model

    style Plan fill:#dbeafe,stroke:#2563eb,color:#000
    style FS fill:#dbeafe,stroke:#2563eb,color:#000
    style SubAg fill:#dbeafe,stroke:#2563eb,color:#000
    style Ask fill:#dcfce7,stroke:#16a34a,color:#000
```

Blue = comes free with `deepagents`. Green = injected by the harness. White =
user-defined config. If `require_tool_approval` is set, every tool above is
additionally wrapped so it `interrupt()`s before executing.

---

## Component selection

| Subsystem | Choice | Why this | Rejected | Why not |
|---|---|---|---|---|
| Top-level orchestration | Explicit `StateGraph` router-plan-dispatch (6 nodes) over N subagents | Plan is structured + inspectable; no extra LLM turn re-polishing specialist answers | Supervisor as `create_agent` ReAct loop (v1.0) | Rewrote specialist answers, plan not inspectable — replaced in v1.1 |
| User-agent runtime | `create_deep_agent` | Planning + VFS + sub-agent delegation built-in | bare `create_agent` | No planning, no scratch space — too weak for project-shaped tasks |
| LLM abstraction | `harness.model_registry` over the `models` table | Provider + key + transport resolved from the catalog, never a name heuristic (ADR-0009) | bare `init_chat_model` on a model name | Can't carry encrypted keys, custom base URLs, or per-model transport |
| Subagent invocation | Direct `invoke_subagent` from the `run_subagent` node, isolated by `checkpoint_ns` | No tool-call indirection; parallelism controlled by the plan, not the model | Compiled subagent wrapped as a `transfer_to_*` tool (v1.0) | Forced a ReAct supervisor; replaced in v1.1 |
| | | | `langgraph-supervisor` library | Younger API, deepagent worker support uncertain |
| Checkpointer | `AsyncPostgresSaver`, shared by supervisor + every subagent | Production-grade; gives time-travel and persistence free; shared instance is what makes the HITL bridge work | `MemorySaver` | Loses everything on restart |
| Cross-thread memory (deferred) | LangGraph `Store` (Postgres-backed) | Future hook for the real persistence layer | Bolt-on now | Premature for v1 |
| Tools — MCP | `MultiServerMCPClient` from `langchain-mcp-adapters` | Per-agent MCP server list, one client | Custom MCP plumbing | Reinventing |
| Tools — builtin | LangChain community tools registered by name | Frontend toggles by name, backend resolves to instance | Hard-coded list per agent | Doesn't scale |
| Subagent registry build | Naive list-all (every owned/subscribed agent goes into the router prompt) | Fine for ≤10 agents, simplest path to v1 | Semantic-search-then-delegate | Overkill for v1 (still deferred) |
| Sub-sub-agents | Defaults (`research-agent`, `summarizer`) merged with per-agent user config | Useful out of the box, configurable when it matters (shipped v1.5) | Fixed defaults only (v1.0) | Too rigid once agents specialised |
| Elicitation | Builtin `ask_user` tool, 1–3 chip questions per batch (ADR-0007/0008) | Structured, resumable, keeps questionnaires out of final answers | Free-text questions in the answer | Wall-of-questions UX; not machine-readable |
| Config + secrets | `models` / `app_settings` tables, Fernet-encrypted keys (ADR-0009/0010) | Single source of truth, editable from the UI, no secrets on disk | `.env` files | Drifts from the DB; secrets in plaintext on disk |
| Skills storage | DB-only — `skills.body` + `skill_assets` (ADR-0011) | No volume mounts, no filesystem/DB sync problem, works multi-replica | Folder on a mounted volume | Two sources of truth; blocks horizontal scale |
| Memory | Standalone MCP server, own DB; extraction runs in the harness (ADR-0001/0002) | Reusable by non-harness MCP clients; no provider key crosses the MCP wire | In-process memory module | Couples memory lifecycle to the harness; OpenAI-only extraction |
| Backend runtime | Self-hosted LangGraph Server (`langgraph build` → Docker) | `useStream`/`useThreads` work unchanged; thread/run/checkpoint REST surface is free | Custom FastAPI | Loses SDK hooks |
| | | | LangGraph Platform managed | Vendor lock for a personal harness |
| Control plane | Custom HTTP routes inside LangGraph Server | One service, one Postgres pool | Separate FastAPI app | Needless second service |
| Frontend | NextJS App Router, chat UI written from scratch on `@langchain/langgraph-sdk/react` | The SDK hooks (`useStream`, `useThreads`) are the reusable part; the UI around them is this project's own | Forking `agent-chat-ui` | Its Activity Panel, HITL cards and time-travel rail would all have had to be built anyway, on top of someone else's shape |
| Auth | None for v1; NextAuth-ready schema | Solo mode = simplest possible v1 | NextAuth from v1 | Premature, slows weekend ship |
| Observability | LangSmith | LLM-specific tracing + eval harness | OpenTelemetry-only | Loses LLM eval surface |
| DB | PostgreSQL 16 | Checkpoints + control plane in one engine | Splitting stores | Ops complexity for no gain |
| Default supervisor model | `claude-haiku-4-5-20251001` (seeded fallback; effective model follows the install provider choice — see changelog 2026-07-16) | Mini-class — handles dependency reasoning for parallel/sequential delegation | Nano-class (gpt-5-nano etc.) | Flakes on dependency reasoning |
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
    supervisor_model: str    # /settings > HARNESS_SUPERVISOR_MODEL env > seeded 'claude-haiku-4-5-20251001' (changelog 2026-07-16)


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
| `skills` | `id`, `owner_id`, `name`, `description`, `version`, `body`, `created_at`, `updated_at` | DB is source of truth (ADR-0011). `body` = SKILL.md markdown. |
| `skill_assets` | `skill_id`, `path`, `content`, `created_at`, `updated_at` | Skill asset files (text-only), PK `(skill_id, path)` |
| `agent_skills` | `agent_id`, `skill_id`, `load_mode` (`always` \| `discoverable`) | Many-to-many |
| `agent_mcp_servers` | `agent_id`, `name`, `url`, `auth_token_encrypted`, `enabled` | Token Fernet-encrypted at rest (ADR-0009); never returned by the API |
| `agent_builtin_tools` | `agent_id`, `tool_name`, `config jsonb` | `tool_name` resolves to a registered LangChain tool |
| `models` | `id`, `owner_id`, `provider`, `model`, `api_key_encrypted`, `enabled`, `is_default`, `deployment`, `base_url` | Provider catalog + encrypted API keys (ADR-0009); source of truth. `deployment` (`local`\|`cloud`) + `base_url` are Ollama's local/cloud endpoint (migration 006). |
| `app_settings` | `key`, `value`, `is_encrypted`, `updated_at` | General app config (owner id, ollama/memory urls, autoseed flags) — ADR-0010 |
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

**Supervisor build.** `build_supervisor(user_id)` compiles the 6-node
`StateGraph` lazily and memoises it per `(user_id, supervisor_settings.updated_at)`
with a 60-second TTL. The agent registry it routes over comes from
`agent_configs WHERE owner_id = :u OR id IN (SELECT agent_id FROM subscriptions …)
OR visibility = 'public'` — in v1 only the first clause ever matches. Registry
rows become **name + description entries in the router prompt**, not tools; the
router picks agents by name inside its structured `PlanLLM` output.

**Subagent dispatch.** The `run_subagent` node calls
`subagent_dispatch.invoke_subagent`, which builds (or reuses) the deepagent —
memoised per `(agent_config_id, version)` — and drives its compiled graph under
`config = {"configurable": {"thread_id": <parent>, "checkpoint_ns": "sub:<name>:<call_id>"}}`.
Same checkpointer as the supervisor, isolated namespace per call. The final AI
message content is extracted (`_message_text`, block-list aware) and written
into `stage_outputs`, where `stage_runner` can splice it into a later stage's
task body.

**What the frontend streams.** The supervisor's compiled graph is what the chat
UI talks to via `useStream` — one thread, one stream. Progress arrives as
`activity_log` entries on state (`router_decided`, `stage_started`,
`subagent_started/finished`, `final_emitted`), which the Activity Panel renders.
Subagent chat models are tagged `nostream`, so their answer tokens are
deliberately *omitted* from the `messages` stream — the answer reaches the user
only through `emit_final`. See ADR-0001.

**Cache busting.** Editing an agent (`PATCH /agents/:id`, or attaching/detaching
a skill, MCP, tool, or sub-sub-agent) increments `agent_configs.version` via
`_bump_agent_version_if_exists`, which busts the memoised entry for the old
version. The next turn picks up the new config. In-flight threads keep the
version they snapshotted — the lock-config-per-thread rule.

---

## Parallel and sequential subagent invocation

Both are **explicit in the plan**, not emergent from tool-calling. The router
emits `PlanLLM { stages: list[list[TaskSpec]] }` — the **outer list is
sequential, the inner list is parallel**.

**Parallel.** Every `TaskSpec` inside one stage is dispatched simultaneously via
LangGraph `Send` edges into `run_subagent`, and `collect_stage` waits for all of
them. "Recommend a movie AND tell me my workout for today" → one stage, two
tasks.

**Sequential.** Stages run in order, and a `TaskSpec` can declare
`depends_on_stages: list[int]`. Before dispatch, `stage_runner` splices the named
upstream stages' real outputs (from the `stage_outputs` reducer) into the task
body — so stage B receives stage A's *actual reply*, not a description of its
expected shape. "Plan my workout based on the diet you suggested" → two stages,
the second depending on the first.

> This replaced v1.1's original behaviour, where a downstream stage only ever
> saw the expected output shape. Shipped as the typed inter-stage data channel
> in v1.5.

**The catch:** the supervisor model still has to be smart enough to *decide*
parallel vs. sequential, and to get `depends_on_stages` right. Nano-class models
flake on this. That's why the default is mini-class
(`claude-haiku-4-5-20251001`), and why the routing prompt includes explicit
examples like:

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

Two interrupt types share one mechanism:

- **`tool_approval`** — a `require_tool_approval` flag on each agent config. When
  a subagent is built, every tool is wrapped to `interrupt({"type": "tool_approval",
  "agent": …, "tool": …, "args": …, "rationale": …})` before executing
  (`subagent_factory.py`).
- **`ask_user`** — a builtin tool injected into every subagent
  (`tools/ask_user.py`), which interrupts with 1–3 chip-shaped questions. See
  ADR-0007 / ADR-0008.

**Flow (the interrupt bridge, ADR-0012).** The subagent calls `interrupt(...)`
and LangGraph pauses it, persisting the pending interrupt under its own
`sub:<name>:<call_id>` namespace. Because `invoke_subagent` drives the subagent
*imperatively* from inside a supervisor node, that interrupt does not unwind on
its own — it would escape the `astream` as a node error. So the dispatch node:

1. reads the subagent's persisted state (`build.graph.aget_state`) to tell
   fresh-start from resume;
2. re-raises the pending payload as a **supervisor-level `interrupt(pending.value)`**,
   which is what reaches the frontend (same payload shape the cards already
   render — no frontend change was needed);
3. on resume, drives the subagent with `Command(resume=decision)` under its own
   namespace, looping while further approvals are pending.

The frontend's `useStream` sees the interrupt event and renders `HitlApprovalCard`
(approve / reject / edit-args) or `AskUserCard` (chips + Submit) inline.

> ⚠️ **Single-subagent stages only.** If a stage fans out to more than one
> subagent (`stage_size > 1`), correct resume needs `interrupt_id → decision`
> mapping plus a frontend interrupt queue. Until then an interrupt inside a
> parallel stage makes that subagent stop with a graceful note rather than pause,
> so the stage never dangles. Deferred — see `DEFERRED.md`.

**Key requirement that makes this work:** supervisor and all subagents share the
same checkpointer instance. If they didn't, the bridge could not find the paused
subagent's state to resume it. **This is non-negotiable** — but it is satisfied
by the runtime, not by us: `langgraph_api` overwrites `graph.checkpointer` on
every run of a factory graph, so the supervisor compiles with `None` ("inherit")
and the subagents, compiled without one, inherit the same instance.

---

## Skills — how they work

A skill is an Anthropic-style markdown pack: a `SKILL.md` (YAML frontmatter with `name`, `description`, `version`; markdown body) plus optional asset files (`references/`, `scripts/`, etc.).

**Storage (DB-only — ADR-0011).** The body lives in `skills.body` and asset files in the `skill_assets` table (text-only). No filesystem, no `folder_path`, no volume mount. `skill_loader.fetch_skills_for_agent` reads a skill + its assets in the subagent factory's open connection; `build_skill_bundle` is a **pure** function over the loaded skills. Existing pre-DB installs are backfilled once at boot by `harness.skill_import` (idempotent, never blocks boot).

**Per-agent assignment.** A row in `agent_skills(agent_id, skill_id, load_mode)`. Two load modes:

- **`always`.** At subagent build time, the SKILL.md body is appended to the deepagent's `instructions` parameter. Asset files are preloaded into the virtual filesystem (so the agent can `read_file('references/X.md')` mid-conversation).
- **`discoverable`.** At subagent build time, the skill is registered as a `load_skill_<name>` tool whose description is the SKILL.md frontmatter description. The agent invokes it when it judges the skill relevant; on invocation, the body is appended to the next assistant message's context and assets are loaded into the VFS.

The discoverable mode is what scales — an agent with 50 attached skills doesn't pay the prompt-bloat cost upfront. The always mode is for foundational identity-shaping skills ("you are a fitness coach with this philosophy").

**Skill CRUD.** The `/skills` control-plane routes accept POST with name/description/version/body + optional assets, insert the row + asset rows in one transaction. PATCH updates the row; omitting `assets` leaves existing assets untouched (body-only editor saves), `{}` clears them, a map replaces them — and it bumps the version of every agent that attaches the skill (lock-config-per-thread). DELETE removes the row (assets cascade).

---

## Configuration & secrets (ADR-0009, ADR-0010)

The app is DB-first: there is **no `.env` file** and no `load_dotenv()`.

- **Provider catalog + API keys** live in the `models` table. Keys are
  Fernet-encrypted at rest (`harness.crypto`, keyed by `HARNESS_ENCRYPTION_KEY`).
  `harness.model_registry` is the single place a model's provider is resolved (a
  DB lookup, never a name prefix) and the single place a key is decrypted and
  passed **explicitly** to `init_chat_model(api_key=…)` — never via `os.environ`.
- **General app config** (owner id, ollama base url, memory server url + bearer
  token, autoseed flags) lives in `app_settings`, read through
  `harness.app_config` (`load_app_config()` async+cached; `current_app_config()`
  sync for hot paths; primed once in the lifespan).
- **Boot-only env** — the handful of values that physically can't come from the
  DB: `DATABASE_URL`/`DATABASE_URI` (reaching the DB), `LANGSMITH_*` (read by the
  LangGraph runtime at boot), `HARNESS_ENCRYPTION_KEY` (decrypts the DB), and the
  memory-server boot values. In docker these come from a setup.sh-generated,
  gitignored `docker-compose.override.yml`; for native `langgraph dev`, export
  them in your shell.
- **Setup** — `scripts/setup.sh` only provisions the DB (start Postgres, ensure
  the `memory` DB, run migrations to create every table) and collects the two
  boot-only secrets that can't come from the DB: the LangSmith key (the runtime
  won't boot without it) and an optional memory-embeddings key. **Provider keys +
  models are added in the app** — Settings → Models & keys (enter model id + key,
  **Test** via `POST /providers/{provider}/test`, Save into `models`). Ollama
  models pick a **local** (host daemon) or **cloud** (remote `base_url` + optional
  key) deployment. Agent/supervisor model choices are hard-enforced against the
  enabled catalog. Re-runs of setup.sh reuse the encryption key and are idempotent.

---

## MCP integration

Per agent, a list in `agent_mcp_servers`: each row has `name`, `url`, `auth_token_encrypted`, `enabled`. At subagent build time, we construct a `MultiServerMCPClient` from the list:

```python
client = MultiServerMCPClient({
    row.name: {
        "url": row.url,
        "transport": "sse" or "streamable_http",  # detected
        "headers": {"Authorization": f"Bearer {decrypt(row.auth_token_encrypted)}"} if row.auth_token_encrypted else {},
    }
    for row in mcp_rows if row.enabled
})
tools = await client.get_tools()
```

The tools returned go into the deepagent alongside builtin tools.

**Secrets (ADR-0009).** `auth_token_encrypted` holds the bearer token **Fernet-encrypted at rest** (`harness.crypto`, keyed by `HARNESS_ENCRYPTION_KEY`), decrypted only at build time. The API is write-only — it accepts `auth_token` on create and returns `has_auth_token`, never the value. A managed secret backend (Doppler / SOPS / Vault) is a future swap — see `DEFERRED.md`.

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

**MCP secret leakage if shared.** MCP tokens are Fernet-encrypted per-agent (`agent_mcp_servers.auth_token_encrypted`). When multi-user flips on, a shared agent would decrypt and use the owner's token at runtime on the subscriber's behalf — so a shared agent must not carry a private MCP token (see `DEFERRED.md` "Cross-tenant secret isolation"). The DB dump itself is safe without `HARNESS_ENCRYPTION_KEY`.

---

## Implementation plan

> **Historical — this build order is complete.** It records how v1.0 was
> assembled, not what to do next. For the current head state read the **Design
> changelog** below; for what's intentionally unbuilt read `DEFERRED.md`.

**Order:**

1. Postgres + migrations (`001_init.sql` … `006_model_deployment.sql`)
2. `db.py` + `models.py` (Pydantic schemas) + `crypto.py` / `app_config.py` / `model_registry.py`
3. `checkpoint.py` (`AsyncPostgresSaver` setup)
4. `skill_loader.py` (DB reader + frontmatter parser + pure load-mode dispatcher)
5. `subagent_factory.py` (`build_subagent(config) -> CompiledGraph`)
6. ~~`subagent_as_tool.py` (wrap subagent as `transfer_to_*` tool)~~ — superseded in v1.1 by `subagent_dispatch.py` (`invoke_subagent` + HITL interrupt bridge)
7. `supervisor.py` (`build_supervisor(user_id) -> CompiledGraph`)
8. `tools/builtin.py` + `tools/defaults.py` (sub-sub-agent definitions)
9. `langgraph.json` (graph registration + custom HTTP routes)
10. Control-plane routes (`agents`, `skills`, `mcps`, `threads`, `settings`)
11. Tests: happy-path per node + integration test for one full chat turn
12. Backend Dockerfile
13. Frontend NextJS scaffold
14. Chat surface on `@langchain/langgraph-sdk/react`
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

### 2026-09-13 — The four deferred items, unblocked

**Change.** All four items this pass had deferred are shipped: the Tailwind toolchain removed, the
`md5(fact)` unique index added, the legacy skills mount deleted, and fenced code blocks highlighted.

**Why they were deferred, and what changed.** Every one was blocked on a verification this
environment cannot perform — no browser onto the app, no Postgres, no package registry. In each case
the fix was to **change the approach so the check became possible**, not to ship unverified:

- **Tailwind.** A screenshot was never the right instrument: `svg { display: block }` shifts icon
  alignment by a couple of pixels in dozens of places, which is exactly what eyes miss. Preflight is
  vendored verbatim into `globals.css` instead, `theme()` calls resolved against the config being
  deleted, so computed styles are identical *by construction*. Proven by diffing the compiled CSS:
  528 rules → 480, **zero selectors added**, no `.rf-*` rule and no Preflight declaration lost
  except the two deliberately-dropped `--tw-content` lines. The 48 removed selectors are unused
  utilities, checked against every `className` string in the app.
- **The unique index.** The blocker was a destructive dedup DELETE against real user memory —
  worsened by `superseded_by`'s `ON DELETE SET NULL`, which would have promoted superseded rows back
  to current truth. The migration now **deletes nothing**: duplicates are superseded by their own
  survivor, using the table's existing mechanism, and leave the partial index's predicate on their
  own. Partial on `superseded_by IS NULL`, as the deferral note insisted — like → dislike → like
  again is legitimate and a full-history constraint would silently drop the third.
- **The skills mount.** Its trigger ("has the backfill run everywhere?") was unanswerable by whoever
  had to act on it. So the backfill moved into the database: migration `007` inlines the three
  `SKILL.md` bodies and applies them `WHERE body = ''`, the same condition the boot importer used.
  Idempotent, recorded by the migration runner, no-op on a fresh install. The mount, the env var,
  `harness.skill_import`, `backend/data/` and the now-caller-less `parse_frontmatter` are gone.
- **Highlighting.** The registry is unreachable here, but a library was the wrong answer regardless:
  `highlight.js` is ~120KB gzipped for a chat bubble. `components/chat/highlight.ts` is ~120 lines
  and costs **1 kB** on the chat route (315 → 316 kB). It emits `{text, kind}` runs that render as
  React elements — never an HTML string, no `dangerouslySetInnerHTML` — so a tokeniser bug is
  cosmetic and can never be an injection. That property is what makes hand-rolling acceptable here.

### 2026-09-13 — Documentation reconciled to v1.12

**Change.** Six ADRs amended (0004, 0006, 0007, 0008, 0009, 0012). This file's
`agent-chat-ui` claim corrected. `CLAUDE.md` and `CONTEXT.md` brought to head.

**Why.** Every one of these documented a decision the code had since stopped honouring — which is
worse than no documentation, because it is trusted:

- **ADR-0007** said "sub-sub-agents do not get `ask_user`". True of every helper the user configures;
  never true of the `general-purpose` helper deepagents auto-adds with the parent's whole tool list.
- **ADR-0008** and four separate prompt strings said the ask budget was "one batch per turn". It is
  keyed on `call_id`, minted per plan task — a five-task plan always granted five.
- **ADR-0009** called the model catalog "hard-enforced". It was enforced on every write path and not
  at dispatch, so a disabled model kept answering through existing agents.
- **ADR-0006** said extraction "runs on the memory server (OpenAI) … so it does not inflate
  supervisor latency". It has run in the harness since v1.9; the conclusion survived but the reason
  named was wrong.
- **ADR-0004** described one idempotency mechanism for two source kinds, and it only worked for one.
- **ADR-0012** rested on undocumented `__pregel_*` config propagation without saying so anywhere.

**The `agent-chat-ui` correction.** Three places said the chat UI is a fork of
`agent-chat-ui`. It never was — it is written from scratch on
`@langchain/langgraph-sdk/react`, and shares only the hooks. The distinction matters when reading
upstream docs or issues against this code: none of the Activity Panel, the HITL card queue, the
route chip or the time-travel rail exists upstream, and `useStream` is the only real overlap.

**Not struck from DEFERRED.md.** The legacy skills mount removal (P0.4) stays deferred: three real
`SKILL.md` files still live under `backend/data/skills`, and the backfill precondition cannot be
checked without the database. Key rotation, per-step subagent time travel, the RSC boundary move and
the `@langchain/react` migration remain deferred as planned; Tailwind removal and the `md5(fact)`
unique index joined them this pass, each with the evidence that stopped it.

### 2026-09-13 — Frontend build quality

**Change.** `Chat.tsx` 900 → 690 lines: six presentational components to `ChatChrome.tsx`, the
interrupt guards to `interrupts.ts`, queue selection to `useInterruptQueue.ts`. One definition of the
ask-user payload. Dead modules deleted. `useList` replaces four hand-rolled fetch blocks. A11y:
the keyboard shortcuts the ask card advertises now exist, the sidebar's delete button is no longer
nested inside its link, the modal traps focus, the transcript is a `role="log"`. Service worker
never-caches same-origin API paths. Markdown links get `rel="noopener noreferrer"`.

**Why.** Mostly ordinary cleanup, but four were real defects rather than tidiness:

- **`<button>` inside `<Link>`** in the thread sidebar. Interactive inside interactive is invalid
  HTML: the delete control was not reachable as a button by keyboard or screen reader, and every
  handler carried `preventDefault` + `stopPropagation` to stop the row navigating — which is the tell
  that someone hit this and patched the symptom. The link is now a stretched overlay sibling.
- **The ask card advertised `A B C to pick · Esc to skip`** and only Escape-inside-the-Other-field
  existed. Same class of problem as the inert route chip: a UI that teaches people it lies.
- **Toasts raised before `ToastHost` mounted vanished.** `toast()` fired into `pushExternal?.()` — a
  failed fetch in a page's first effect showed the user nothing at all.
- **The service worker's never-cache rule matched on origin only.** True today because the backend is
  a different host under compose; false the moment this sits behind a reverse proxy serving the API
  from the same host, at which point streamed runs become eligible for `defaultCache`. Silent, and
  reads as a stale UI rather than as a caching bug.

Also `useMemo(() => new Date(), [threads])`, which is not a clock — "now" only moved when the thread
list changed, so a sidebar left open for an hour still said "2m ago".

**Two items deliberately not done**, both from the phase plan:

- **Removing the Tailwind toolchain.** The premise ("zero utility classes") is true of `utilities`
  and `components` but not of `base`, which is Preflight. Diffing Preflight against globals.css's own
  reset leaves `svg { display: block }` — every icon in the app is an inline SVG, and losing it nudges
  vertical alignment inside every button and chip — and `h3`-`h6` font-size, which is what markdown
  emits for `###` and below. The fix is ~8 CSS rules; the missing part is verification, and this
  environment cannot render the app or a synthetic page to compare. Deferred with the diff.
- **Syntax highlighting in chat bubbles.** `highlight.js` and `shiki` are both hundreds of KB for a
  chat bubble. The language name is surfaced on the code block instead, which is the part that
  carries information. The `rel="noopener noreferrer"` half of that plan item — the actual defect,
  since model output links to wherever a research sub-agent has been — shipped.

`Chat.tsx` landed at 690 lines, not the ~250 the plan named. The remaining bulk is `useStream`
container logic — submit, resume, branching, titling — and splitting that means threading the stream
through props on the HITL paths the last four phases were spent stabilising. Not worth it for a line
count.

### 2026-09-13 — The extractor gets a cursor that actually moves

**Change.** New `apps/memory-server/migrations/004_extraction_cursors.sql`: a real
`extraction_cursors` table plus an equality index on `semantic_facts (owner_user_id, source)`.
`find_last_source_cursor` is deleted. `apply_extraction` validates its `source` and short-circuits
when already applied. Insert + supersede + cursor move in one transaction (`semantic.write_extraction`).
`recall_facts` is bounded and confidence-ranked. Seed confidences scaled down. Episodic rows trimmed
at write time. `/healthz` checks the database.

**Why.** Four defects that compound into "burns an LLM call per turn forever, and sometimes writes
contradictions".

- **The cursor only existed as a side effect of inserting a fact.** It was recovered by reading back
  the most recent `semantic_facts.source` matching the thread. But the extractor's own prompt says
  producing zero facts is the common outcome — and zero facts means no row, no cursor, so the same
  slice was re-sent on the next turn, and the turn after, growing each time. The cursor now moves on
  every apply, zero facts included. That one property is what migration 004 is for.
- **The recovery query used an unescaped `LIKE`**, so a `_` anywhere in a thread id was a
  single-character wildcard. Thread ids are UUIDs today, which is the only reason it never bit. Gone
  with the helper.
- **`apply_extraction` is an MCP tool and trusted its `source` argument** — any string, including one
  already applied, so any retry double-inserted the whole batch. It is now parsed against the two
  formats ADR-0006 locks, and an already-applied source is a no-op.
- **Insert-then-supersede were separate auto-committing calls.** A fact superseded between them left
  both rows with `superseded_by IS NULL` — two contradictory current truths, unwalkable-back. One
  transaction now, with the supersede adjudication (strictly-higher-confidence, server-authoritative)
  done up front so the write itself is dumb.

**Two more, smaller but live.** `recall_facts` was unbounded while being spliced into every chitchat
prompt; it is now capped and ordered by confidence, so truncation drops the least-certain facts. That
reorders the profile block and the `existing_facts` the extractor sees; harmless because the
extraction prompt addresses facts by explicit `id=`, never by position. And
seeded facts sat at 0.95 while the extraction prompts cap the model at 0.95 and supersession requires
*strictly* greater — meaning a fresh install shipped fabricated preferences that permanently
outranked anything the user said. The ladder is scaled (0.95/0.9/0.85 → 0.8/0.75/0.7), preserving its
shape.

**A failing extraction still retries, deliberately.** The cursor advances only on a successful apply,
so a failure re-sends the slice next turn along with whatever is new. That converges as soon as one
call succeeds and costs at most one LLM call per user turn — extraction is triggered per turn, not on
a timer, so there is no runaway.

**Not done.** The `md5(fact)` unique index from the phase plan. It needs a dedup DELETE over existing
rows, and no Postgres can run in the authoring environment — an unverified destructive DELETE against
a user's memory store is not worth a redundant-row guard. Deferred with the two design notes that
make it correct (it must be partial on `superseded_by IS NULL`) — see `DEFERRED.md`.

**Verification.** First `apps/memory-server/tests/`. Source parsing and the supersede index remap are
pure and always run; the migration, the transaction and the cursor upsert are DB-gated and skip
without Postgres, which is what they do in this environment.

### 2026-09-13 — One ask-user policy, enforced by a marker

**Change.** The router now ends an under-specified task with `MISSING: <axis>, <axis>`, and
`ask_user`'s strategy block reads that marker as the ask/don't-ask switch. The batch cap's prompt
wording is corrected from "per turn" to "per task" in all four places it appeared. The
`general-purpose` sub-agent is now harness-supplied so it receives the strategy block. `chitchat`
is stated to ask in prose, permanently.

**Why.** Three defects, one theme: the policy existed in two prompts that disagreed.

- **The block contradicted the router.** `INSTRUCTION_BLOCK` said "prefer not asking — most users
  prefer a sharp draft"; router rule 5 said "do NOT assume defaults on the user's behalf". Both are
  reasonable, neither is conditional, and the model resolved the conflict arbitrarily per turn. The
  marker makes the two halves complementary: with it, ask about exactly those axes; without it,
  judge — leaning towards answering with assumptions stated. "Without it, don't ask" would have been
  wrong: direct mode has no router upstream, so no direct turn ever carries a marker. Rule 5
  previously said "state the gap plainly", which left the phrasing to the model and therefore left
  the specialist nothing reliable to key on.
- **The prompts named a scope the code never enforced.** The cap is keyed on `call_id`, which is
  minted per plan task — so a five-task plan grants five budgets, not the one the prompt promised.
  Per-task is the right behaviour (three specialists have three independent clarifications), so the
  wording moved, not the code.
- **`general-purpose` had the tool and none of the guidance.** deepagents auto-adds that helper with
  the parent's *entire* tool list (`graph.py:631-635`), `ask_user` included, under a one-sentence
  prompt. Every other helper sets `tools` explicitly and so inherits nothing. Supplying our own spec
  suppresses the auto-add and lets `_with_ask_user_guidance` append the block to whichever helpers
  actually inherit — keyed on the same condition deepagents uses (`"tools" not in spec`), so the two
  cannot drift.

**Verified, not assumed.** An ask from a sub-agent is an interrupt two subgraph levels below the
supervisor, and nothing in the ADR-0012 bridge is level-aware. `test_hitl_dispatch.py` now drives
that round trip end to end: it pauses, resumes, and the card is attributed to the *agent* rather
than the helper (the tool stamps its payload from dispatch-scoped contextvars), which is the right
answer for a user who has never heard of the helper. The shared `call_id` also means a helper spends
its parent's one batch — consistent with "one batch per task".

**Not done.** No hard gate on asking; `ask_user_enabled` stays the per-agent opt-out.

### 2026-09-13 — Parallel delegation becomes visible (and bounded)

**Change.** `task` tool calls render as nested sub-agent rows in the Activity Panel instead of
opaque `task` chips. `max_concurrency` caps one agent's concurrent work. Harness-side delegation
guidance added to the agent prompt, and the router's parallel examples widened. `CONTEXT.md` gains
the naming table and the tool-inheritance rule.

**Why.** Nothing here builds concurrency — **both levels already ran in parallel**. deepagents' own
prompt says "launch multiple agents concurrently whenever possible, use a single message with
multiple tool uses", `create_agent` turns each pending tool call into its own `Send`, and the Pregel
runner schedules them as real asyncio tasks. The supervisor's stage fan-out has worked since v1.1.

What was missing was everything around it:

- **Visibility.** A sub-agent delegation arrived on the same channel as any other tool call, so an
  agent running three helpers concurrently looked exactly like one making three unremarkable tool
  calls. The panel now promotes them to rows, and several `running` at once is the proof.
- **Reinforcement.** The harness contributed *zero* delegation guidance of its own — all of it was
  deepagents' default text. Models still serialise independent work unless told twice, so the second
  telling is worded around the concrete mistake (one call, wait, next call).
- **A ceiling.** There was no concurrency cap anywhere, in deepagents or here, so fan-out width was
  whatever the model emitted. Ten simultaneous helpers is ten simultaneous provider calls on one
  key. `max_concurrency` on the child config is a plain RunnableConfig key the Pregel executor
  honours as a semaphore.
- **A name.** The code says "sub-sub-agent" (relative to the supervisor) and the UI says "sub-agent"
  (relative to you); both are right from their own vantage point and the disagreement was
  undocumented. `CONTEXT.md` now carries the three-layer table and the rule for which to use where.
  The sub-agent form's tool hint was also actively wrong — it implied inheritance from the parent,
  when a layer-3 helper gets exactly the builtin tools named in its own config and nothing else.

**Impact.** `activityReducer.ts` (`ChildRow`, extraction, live path), `ActivityPanel.tsx`
(`ChildRowView`), `globals.css`, `SubSubagents.tsx` (hint); `subagent_dispatch.py`
(`max_concurrency`), `subagent_factory.py` (`DELEGATION_INSTRUCTIONS`), `router_prompt.py`;
`CONTEXT.md`. Frontend 35 → 40 tests.

**Classification.** Tweak — additive throughout; no schema change and no new event kinds.

### 2026-09-13 — Direct-to-agent mode (second graph)

**Change.** New `agent` graph (`harness/direct.py`) registered beside `supervisor`, and the
composer's `auto-route` chip becomes a real picker. See [ADR-0014](docs/adr/0014-direct-to-agent-mode.md).

**Why.** Every turn paid for a router LLM call even when the user already knew who should answer.
The supervisor is now **fully bypassed** in direct mode — no routing, no chitchat node, no
`emit_final` wrapper — so a direct turn costs exactly one dispatch.

Rejected a `force_agent` flag on the supervisor: its state is plan-shaped (`stages`,
`stage_outputs`, dependency splicing) and none of it applies, so a bypass would leave every one of
those channels meaningless on every direct turn. Rejected one-graph-plus-N-assistants, the more
native answer, because it needs an assistant row lifecycle-synced per agent on every create, rename
and delete.

Three things the supervisor was silently providing had to be re-provided:
- **The panel's opening event.** The reducer opens a turn *only* on `router_decided`, so the direct
  graph emits one with `mode: "direct"`. A new event kind would have been dropped silently by the
  frontend allowlist.
- **Post-turn memory extraction**, scheduled from `chitchat_node` and `emit_final_node` — neither
  runs here, so a direct thread would have stopped learning with no signal.
- **A replay-stable `call_id`.** It *is* the subagent's `checkpoint_ns`, so a `begin` node seals it
  into state; a node that re-runs on resume cannot mint one.

**Also.** The `auto-route` chip had been an inert `<span>` — styled, with a chevron implying a menu
that never existed — next to two equally inert buttons. The chip is now real; the other two are
removed until they do something.

**Impact.** New `harness/direct.py`, `components/chat/RouteChip.tsx`, ADR-0014;
`langgraph.json` + `Dockerfile` (second graph), `supervisor.py` (`finished_event` extracted for
sharing), `Composer.tsx`, `Chat.tsx`, `activityReducer.ts` (`direct` mode, and the `error` field's
frontend half — a P1 loose end a P7 test caught), agent detail page, `globals.css`.
Backend 180 → 187; frontend 33 → 35.

**Classification.** Refactor — a new graph and a new run-config key, additive throughout. No schema
change: the binding rides in thread metadata, which the server already persists.

### 2026-09-13 — One failing specialist no longer takes the whole turn down

**Change.** `run_subagent` dispatches through a module-level `_run_guarded`: `asyncio.wait_for` with
a 600 s per-leg budget, `GraphBubbleUp` re-raised first, everything else converted into a failure
*result*. `subagent_finished` gains an optional `error`. A `RetryPolicy` on the router only. MCP,
memory, loopback-SDK and OpenAI calls all get deadlines. Always-mode skill assets finally reach the
agent. The HITL tool gate fails closed.

**Why.**

- **Sibling loss.** LangGraph cancels every in-flight `Send` sibling when one raises a
  non-`GraphBubbleUp` exception (`pregel/_runner.py`). So one provider hiccup in one specialist
  discarded the *completed* answers of every other specialist in the same parallel stage. Now a
  failure is a result, not a raise, and `emit_final` renders it as that agent's section.
- **Two strings, not one.** `content` is rendered verbatim into the chat bubble, spliced into
  downstream stage tasks and persisted forever; a provider's `APIStatusError.__str__` carries the
  raw response body. The user-facing note and the technical `error` are deliberately separate, and a
  test asserts a secret in the error never reaches the bubble.
- **The masquerade.** A leg cancelled by the deadline leaves its namespace with messages, no pending
  interrupt, and `next != ()`. Re-entering would take the "already complete" path and return the
  last message as the answer — for an early abort, the *task text echoed back* as if the specialist
  wrote it. No path re-enters today; the dispatch now raises loudly if one ever does.
- **Nothing had a deadline.** The MCP SDK's default read timeout is **300 s**, so a stalled MCP or
  memory server held a turn for five minutes and looked exactly like a dead one. Memory recall runs
  *before the first token* of a chitchat reply, so it gets 3 s. The loopback SDK client talks to the
  server it runs inside — unbounded, a wedged server hung on itself.
- **Skill assets were broken three ways**, not one: monkeypatched onto `ainvoke` while dispatch
  streams, written as `dict[str, str]` where deepagents reads `dict[str, FileData]`, and keyed
  relatively where the backend treats the VFS as absolute. The Test panel only *looked* like it
  worked.
- **`None` was approval.** The HITL wrapper treated a malformed or empty resume as approve, silently
  executing the very tool the user asked to gate.

**Not retried, deliberately:** `run_subagent` (after the guard it raises nothing but
`GraphBubbleUp`, it is non-idempotent, and a retry *is* the aborted-leg path) and `chitchat` (it
streams before a failure could occur, so a retry double-emits). The predicate is bespoke because
langgraph's `default_retry_on` is an everything-except-a-blocklist and would retry a 400 or a 401.

**Impact.** `supervisor.py`, `subagent_dispatch.py`, `subagent_factory.py`, `skill_loader.py`,
`memory_client.py`, `lg_client.py`, new `mcp_connection.py` (centralises the per-transport timeout
typing trap — `streamable_http` wants `timedelta`, `sse` wants `float`); memory-server
`embeddings.py`, `extractor/llm.py`. Backend 165 → 180 passing.

**Classification.** Tweak — no schema change. `subagent_finished.error` is additive on an existing
kind, chosen over a new kind because the frontend's event allowlist would drop an unknown one
silently.

### 2026-09-13 — The HITL round-trip stops looking frozen

**Change.** `SubagentRow.status` gains `"awaiting"`, fed by the `subagent_asked_user` /
`subagent_user_responded` custom events the backend already emitted and the frontend was throwing
away. The ask card collapses to an echo of what you chose while the resume is in flight. The typing
indicator is no longer suppressed once you have answered. The queue banner names the specialists
still waiting.

**Why.** Answering a question was the deadest moment in the product, and none of it was a routing
or recompute problem — the router does not re-run on resume (the plan is already checkpointed).
What actually happens is a real subagent model call with nothing narrating it, and every liveness
cue was gated on `!interruptPending`, which stays true for that entire window. So the instant you
submitted: the indicator vanished, the card sat unchanged, and the specialist's row kept rendering
as "running" with a ticking clock while the thing being waited on was *you*.

Three separate fixes, one feeling:
- The row is honest about who is blocking — `awaiting` while parked, back to `running` the moment
  the answer is submitted, with the elapsed clock frozen in between.
- The card shows the answer back instead of the unchanged question. Deliberately the card's own
  state, **not** a synthetic human message injected into the transcript: the ask/answer exchange
  lives in the subagent's messages, never the supervisor's, so a fake bubble would vanish the moment
  real state arrived.
- `resuming` is tracked separately from `interruptPending`, because being asked and having answered
  are different states that were sharing one flag.

`subagent_asked_user` and `subagent_user_responded` were being emitted and silently dropped by
`coerceCustomEvent`'s allowlist — the same shape of trap that made P1's event design pick an
existing kind over a new one.

**Impact.** `activityReducer.ts` (new events, `awaiting` status, `awaitingCount`),
`useActivityStream.ts` (coercion), `ActivityPanel.tsx`, `AskUserCard.tsx`, `Chat.tsx`,
`globals.css`. Frontend: 33 tests passing, typecheck and `next build` clean.

**Classification.** Tweak — additive status member and two additive event kinds; no schema change.

### 2026-09-13 — Chat reliability: cards that can't freeze, and the ask memo survives a pause

**Change.** HITL cards release on stream error and are keyed by interrupt id. `reconnectOnMount`
plus a Stop control. Titling moves to `onFinish`. The `startsWith("{")` transcript filter is
replaced by a router-plan shape check. Branch navigation is memoised and history drops 200 → 25.
The JS typewriter becomes a CSS reveal. `ask_user_context` no longer clears its dedup memo when the
dispatch merely pauses.

**Why.** The through-line is that a paused or failed turn had no way back.

- **`stream.submit` resolves even on failure** — the SDK catches everything into its own `error`
  state — so neither awaiting it nor a `try/catch` could tell a card its resume had died. The card
  stayed disabled forever, and the composer is disabled while an interrupt is pending, so reload was
  the only exit. That was the most user-visible bug in the system.
- **The queue reused one card instance.** With a different question count in the next payload that
  submitted a wrong-length `answers` array or threw on a missing index. Keying by `Interrupt.id`
  fixes it and resets the busy latch for free.
- **`ask_user_context` cleared its seen-set in a `finally`**, and the supervisor-level `interrupt()`
  raises straight through that block — so the memo was wiped at *every* pause. On resume the
  replayed batch looked new, firing a second `subagent_asked_user` event (a duplicate question row
  in the panel, exactly what the "only emit on first-seen" comment was written to prevent) and
  resetting the one-batch-per-dispatch cap, so an agent could ask again after every answer.
- **The transcript filter deleted real answers.** Any assistant reply beginning with `{` was dropped
  while still sitting in thread state. Router output cannot reach persisted state at all —
  `router_node` returns no `messages` key — so the guard only ever had to catch a live chunk.
- **Render cost.** `getMessagesMetadata` is an uncached getter that walks the whole checkpoint
  history and re-maps every message of every state; it was called per user message *inside the
  render loop*, on a component that re-renders on every stream tick and every 100 ms while a panel
  is live. The typewriter re-parsed the entire markdown document ~60×/second on top of that.

**Impact.** `Chat.tsx`, `AskUserCard.tsx`, `HitlApprovalCard.tsx`, `Composer.tsx`,
`MessageBubble.tsx`, `useActivityStream.ts`, `useMediaQuery.ts`, `globals.css`, `icons.tsx`;
backend `tools/ask_user.py`. New `components/chat/messages.ts` (pure transforms, extracted so they
are testable without a DOM) and the project's first `vitest.config.ts`.

**Classification.** Tweak. No schema or contract change; `Composer` gains two optional props.

**Verification gap.** Frontend changes are type-checked but **not test-run**: a `pnpm add` for
jsdom/testing-library failed against the sandboxed global pnpm store and pruned `node_modules`,
which pnpm could not then rebuild in that environment. Run `pnpm install` in `frontend/` before
trusting `pnpm typecheck` / `vitest`. Backend: 156 passing.

### 2026-09-13 — Boot safety, and the control plane gets its missing authorization

**Change.** Both migration runners take a `pg_advisory_lock`. The provider probe validates
caller-supplied `base_url`s and stops following redirects. `model_params` is filtered through an
allowlist. `build_chat_model` raises on a model that is not enabled. Ten `/agents/{id}/…` routes
gain an ownership guard. `PATCH /models` rolls back on a missing row. `X-Harness-User` is only
honoured behind a flag. `/health` reports fail-soft boot errors.

**Why.** Five of these were latent rather than theoretical:

- **Two runners, no lock.** The API process and the langgraph-api queue worker *both* enter the
  control plane's lifespan, so `migrate.run()` was already being called concurrently on every boot.
  Unserialised, the loser dies on a duplicate `CREATE TRIGGER` or the migrations-table primary key.
- **SSRF with a credential attached.** `POST /providers/{p}/test` fetched a caller-supplied
  `base_url` with redirects on and echoed the result back, on a route that also accepts a plaintext
  API key. The guard is deliberately narrow — Ollama's whole point is running on `localhost`,
  `host.docker.internal` or a LAN box, so a private-range blocklist would break the feature it
  protects. Link-local is what fronts cloud metadata, and that is what is blocked.
- **`model_params` could redirect a key.** It was splatted into `init_chat_model(**kwargs)`, and
  `base_url` is not `setdefault`-ed on non-Ollama providers, so one request body could ship the
  decrypted key anywhere — via `POST /agents/test`, with no DB write and nothing persisted.
- **The catalog was enforced at write time only.** `build_chat_model` never re-checked
  `is_enabled`, and on a miss fell through to the newest *any* keyed model for the provider. So
  disabling or deleting a model did not stop it: the agent kept running on a sibling's key. ADR-0009
  calls the catalog "hard-enforced"; it now is. Paired with `return_exceptions=True` on the
  supervisor's build gather, because a stale agent config must fail its own build without taking
  every other agent down with it.
- **Ten routes had no authorization.** Skills, MCP servers, builtin tools and the sub-subagent list
  never derived a user, while their siblings three lines away did. One helper supplies the missing
  403 *and* the 404 that `_bump_agent_version_if_exists` was written to enable and that no caller
  ever used.

**Impact.** `migrate.py` (both), `provider_probe.py`, `model_registry.py`, `control_plane/agents.py`,
`control_plane/models.py`, `control_plane/_helpers.py`, `control_plane/app.py`, `supervisor.py`,
`memory_server/{migrate,server}.py`. Suite 116 → 155.

**Classification.** Tweak — no schema change. `/health` gains a `boot_errors` key when degraded;
it stays 200, because a degraded install is still usable and a 503 would restart-loop the container
instead of letting the user fix the cause.

**Not done.** Removing the legacy skills mount (`DEFERRED.md`) — `backend/data/skills` still holds
three real `SKILL.md` files and whether they have been backfilled into the DB is unverifiable
without a database. Deleting the only path to that data on an assumption is not a tweak.

### 2026-09-13 — The harness stops owning a checkpointer; the supervisor graph becomes testable

**Change.** `build_supervisor` takes a `checkpointer: Checkpointer = None` kwarg and no longer
calls `get_checkpointer()`. `harness/checkpoint.py` is deleted, along with the eager
`get_checkpointer()` in the control-plane lifespan. New `tests/dbutil.py` holds the Postgres
helpers four test modules each carried a private copy of, and `conftest.py` gains a
`FakeChatModel` + `supervisor_env` fixture.

**Why.** `langgraph_api.graph` does `graph_obj.copy(update={"checkpointer": checkpointer})`
unconditionally for factory graphs, so the `AsyncPostgresSaver` we compiled in was overwritten on
every single run. It bought nothing and cost a second 20-connection pool plus a `setup()` that ran
its `CREATE TABLE` DDL from **every** process at boot (the API process and the queue worker both
enter the lifespan) to create tables nobody read. The shared-saver invariant ADR-0012 depends on is
unchanged — the runtime supplies it.

The test scaffolding is the other half. Nothing imported `build_supervisor`, so the gather over
agent builds, the router's unknown-agent fallback and `emit_final`'s no-re-polish rule had no
coverage at all; they were reachable only by running the real app against Postgres with a provider
key. Patch targets are load-bearing and fail silently when wrong: `supervisor.py` binds most of its
collaborators with `from … import`, so they must be patched as `harness.supervisor.<name>`, while
`build_model_for` is called through the module and is patched at its home.

**Impact.**
- `backend/src/harness/supervisor.py` — `Checkpointer` import, new kwarg, eager fetch removed.
- `backend/src/harness/control_plane/app.py` — import + lifespan call removed.
- `backend/src/harness/checkpoint.py` — **deleted**.
- `backend/tests/dbutil.py` — new: `postgres_reachable`, `requires_db`, `sync_run` (keeping the
  load-bearing `get_engine.cache_clear()`), `migrated_fixture`. The dead, weaker `has_db` fixture
  is gone.
- `backend/tests/test_supervisor_graph.py` — new: 5 tests, no DB, no provider key.
- Suite: 111 → 116 passing, and the supervisor tests run in 0.5 s instead of 31 s because they no
  longer dial Postgres.

**Classification.** Tweak — one parameter, one deletion. No schema change, no contract change.

### 2026-08-29 — Activity events drop the answer text and the plan copy

**Change.** `subagent_finished` no longer carries `content` (the subagent's
whole answer) and `router_decided` no longer carries `stages` (the whole plan).

**Why.** Re-measuring after the transcript change below, the run-stream payload
was still 280 KB. These were the remainder. The reducer consumes exactly
`call_id`/`ts`/`duration_ms`/`transcript` from `subagent_finished` and
`mode`/`rationale` from `router_decided` — verified against
`activityReducer.ts`, `ActivityPanel.tsx` and `useActivityStream.ts`; neither
dropped field is read anywhere. `stages` also duplicated data already present:
each task is carried per-agent in `subagent_started.task`, and after dependency
splicing a task can hold up to `_DEP_SPLICE_CAP` (8 KB) of upstream context — so
the plan copy multiplied that across the whole fan-out, in cumulative state.

`subagent_finished.content` was also an ADR-0001 violation in substance: the
panel narrates *how*, not *what*, yet every subagent's full answer was being
persisted into the panel's own log — a second copy of what `emit_final` already
puts in the AIMessage.

**Impact.**

- `backend/src/harness/supervisor.py` — `content` dropped from both `subagent_finished` constructions (normal and missing-agent placeholder); `stages` dropped from `router_decided`.
- `frontend/components/chat/activityReducer.ts` — both fields marked optional with a note that the reducer must not read them, so old checkpoints still type-check.
- `frontend/components/chat/__tests__/activityReducer.test.ts` — a timeline built with neither field must still be complete (mode, rationale, task, duration, tool chips).

**Classification.** Tweak — two event dicts. No schema change; additive-safe for
existing checkpoints.

**Measured progression** across this and the two entries below, same two-agent
turn: `/runs/stream` **655,827 B → 280,543 B** after the transcript change;
`/history` 656,620 B → 278,784 B; `/harness/threads` 886,889 B → sidebar select
applied. Re-measure after this entry.

### 2026-08-29 — The sidebar thread list stops shipping every thread's state

**Change.** `GET /harness/threads` now passes an explicit `select` to
`threads.search` — `thread_id`, `created_at`, `updated_at`, `metadata`. The
delete-cascade BFS selects `thread_id` alone.

**Why.** Without a `select`, `threads.search` returns **every** column,
including `values` — each thread's full message history *and* its cumulative
`activity_log`. At `limit=200` that was an **886 KB response for a sidebar**
that renders a title and an id, refetched on load, after every new thread, and
after every title write (observed twice within two seconds in one run). It grows
with every thread and every turn, forever. The delete cascade was worse in
principle: `limit=500` with full state, to read `thread_id`.

`frontend/lib/control-plane.ts::ThreadSummary` declares exactly the four fields
now selected, and the UI reads only `thread_id` and `metadata.title` — so the
other ~880 KB was never used.

**Measured.** On a fixture carrying 400 KB of `values`: **400,270 B → under
2,000 B**, with owner scoping (which reads `metadata`) still correct.

**Impact.**

- `backend/src/harness/control_plane/threads.py` — `_LIST_SELECT`; both `threads.search` call sites narrowed.
- `backend/tests/test_thread_list_payload.py` — new: pins the field set, asserts an absolute response ceiling, and checks owner filtering still works with the narrowed select. Verified to fail if `select` is removed.

**Classification.** Tweak — one query, no schema or contract change (the route's
JSON shape is unchanged; it simply stops carrying unused keys).

**Context.** Found while re-measuring after the transcript-projection change
below. Same defect class — cumulative state shipped wholesale to a client that
reads a fraction of it — and on this evidence the larger of the two.

### 2026-08-29 — Activity transcripts carry no message bodies (69× smaller payload)

**Change.** `subagent_dispatch._project_message` no longer carries message
`content`, and tool-call `args` are capped at 200 chars. A projected transcript
is now `role` + optional `name` / `tool_calls` / `tool_call_id`.

**Why.** `transcript` lands in `activity_log`, which is cumulative for the life
of a thread (ADR-0001, so the panel rehydrates on reload and time-travel). Every
`values` stream event ships the whole state, and the browser re-parses and
re-reduces it on each update — so anything carried there is paid for on every
update of every later turn. We were carrying up to 4 KB × 120 messages per
subagent (~480 KB a turn, ~1 MB for a two-agent stage) that **nothing read**:
the frontend's only consumer, `extractToolsFromTranscript`, uses exactly `role`
and `tool_calls`. Observed on a 41-second-old thread: a 656 KB run-stream
response plus an immediate 656 KB `/history` fetch.

Tool-call args needed bounding for the same reason — deepagents' `write_file` /
`edit_file` put whole file bodies in `args`, unbounded. The panel renders at
most 80 chars (`ARGS_PREVIEW_MAX`), so 200 is headroom, not a limit worth paying
for forever.

This also resolves an ADR-0001 tension: the panel narrates *how*, not *what*,
yet subagent answer text was being carried into the panel's own data structure
and persisted in the checkpoint. LangSmith retains the full record.

**Measured.** A worst-case 80-message transcript with large file writes:
**1,000,004 B of message bodies → 14,420 B projected (69×)**, with all 40 tool
calls still surfaced.

**Impact.**

- `backend/src/harness/subagent_dispatch.py` — `_project_message` drops `content`; new `_cap_args`; `_TRANSCRIPT_MAX_CHARS_PER_MSG` → `_TRANSCRIPT_MAX_ARG_CHARS = 200`.
- `backend/tests/test_transcript_projection.py` — new: pins the no-body contract, arg capping, and an absolute byte ceiling (the ratio matters less than the fact that cumulative state stays small).
- `frontend/components/chat/__tests__/activityReducer.test.ts` — fixtures updated to the real shape.

**Classification.** Tweak — one projection function. No schema change; the
reducer never read the dropped fields, so old checkpoints still render.

**Context.** Found while chasing a ~30s stall after answering a HITL question.
The run log showed the backend leg was **6.2 s** (`ttfb_ms=7.0`), which ruled out
the supervisor-rebuild / MCP-timeout / cache-TTL theories and pointed at
client-side work instead. Re-measure before pursuing those.

### 2026-08-29 — HITL cards show a pending state on submit (they looked frozen)

**Change.** `AskUserCard` and `HitlApprovalCard` now latch their `busy` state on
submit and say what is happening (*"Sending your answer — <agent> is picking up
where it left off…"*, button → *"Sending…"*).

**Why.** Both did `setBusy(true); try { onResume(...) } finally { setBusy(false) }`.
`onResume` is synchronous — it calls `stream.submit` without awaiting — so React
batched `true → false` within one tick and **no frame ever rendered the busy
state**. The card stayed fully interactive, and because the typing indicator is
deliberately suppressed while `interruptPending`, nothing on screen changed for
the whole resume round-trip. That round-trip restarts the paused subagent, which
normally means another model call: seconds of apparent freeze, and nothing to
stop the user clicking submit twice.

Reported after the first live parallel-HITL turn — the mechanism worked, the
feedback did not.

**Impact.**

- `frontend/components/chat/AskUserCard.tsx` — latched `busy` (cleared only if the submit itself throws), reset on `payload.request_id` change so the *next* queued question isn't born disabled; pending hint + button label.
- `frontend/components/chat/HitlApprovalCard.tsx` — same latch, re-entrancy guard, pending hint + button labels.
- `backend/tests/test_hitl_dispatch.py` — asserts the completed sibling is not re-run on resume (a duplicated `stage_results` entry would render the same agent twice in `emit_final`). Confirmed it is not.

**Classification.** Tweak — two components, no contract change.

### 2026-08-29 — Config-drift snapshot repaired (it had never worked in production)

**Change.** `subagent_dispatch._ensure_version_snapshot` now reads and patches
thread metadata through the LangGraph SDK client (`harness.lg_client`) instead of
`langgraph_runtime.ops.Threads`, and serialises the read-modify-write with a
per-thread `asyncio.Lock`.

**Why.** The import never resolved in the licensed runtime image — `dir()` on
that module at runtime returns `['TYPE_CHECKING']`, nothing else. Every call
therefore fell into the function's `except` and returned `current_version`
without writing anything, so **`thread.metadata.agent_versions` was never
populated and the config-drift banner was permanently dark.** Production logs
show `agent.version_snapshot_failed: cannot import name 'Threads' from
'langgraph_runtime.ops'` on every dispatch, and every `/agent_versions` response
at exactly 33 bytes — `{"stale":false,"stale_agents":[]}` — including right
after an agent was edited twice.

This also means the two drift fixes earlier today were inert: the version bumps
were landing in `agent_configs`, but nothing was ever recorded on the thread to
compare them against.

`control_plane/threads.py` already knew this — its module docstring says the
licensed runtime *"does not expose a Python `Threads` ops class"* and it has used
the SDK over HTTP loopback all along. The dispatch simply never got the memo, so
this change moves the shared client into `harness.lg_client` and points both at it.

**The lock is not incidental.** `threads.update` replaces metadata wholesale, so
two dispatches snapshotting one thread concurrently lose an entry: both read the
old metadata, both merge their own agent, the second write clobbers the first.
Parallel stages make that the common case — in the thread that motivated
ADR-0013 both subagents called this within the same millisecond. Verified by
disabling the lock and watching the regression test report
`{'agent-b': 7} == {'agent-a': 1, 'agent-b': 7}`.

**Impact.**

- `backend/src/harness/lg_client.py` — new: the shared `@lru_cache`d SDK client.
- `backend/src/harness/control_plane/threads.py` — its private `_client` now aliases the shared one.
- `backend/src/harness/subagent_dispatch.py` — SDK-based snapshot; `_thread_locks` + `_thread_lock`; double-checked memo under the lock.
- `backend/tests/test_version_snapshot.py` — 4 new tests: first dispatch writes and preserves existing metadata, an existing snapshot is read back without writing, concurrent dispatches keep both entries, and a client failure is non-fatal.

**Classification.** Tweak — one new module, one substituted call path. No schema change.

**Verification.** Backend 102 passed / 42 skipped; ruff clean on changed files.
The SDK call path itself is exercised against a fake client — end-to-end
confirmation is one real two-agent turn showing `agent_versions` populated and
`/agent_versions` returning more than 33 bytes.

### 2026-08-29 — v1.11: Parallel-stage HITL (ask while siblings keep working)

**Change.** A subagent in a parallel stage can now pause and ask the user. Its
siblings are not cancelled — they run to completion in the same superstep. When
several ask at once the questions queue and drain one card at a time. Full
rationale in [ADR-0013](docs/adr/0013-parallel-stage-hitl.md).

**Why.** ADR-0012 deferred this and substituted a canned note
(`_PARALLEL_HITL_NOTE`) whenever `stage_size > 1`. That silently dropped half of
a two-part request in thread `01a04477-42c8-77a3-80dd-886e1e068dcb` while the
run reported `status=success`. It was not a router error: `router_prompt.py`
rule 5 tells the router to leave ambiguity for the specialist's `ask_user`, and
rule 3 tells it to parallelize independent specialists — the prompt steers
directly into a plan the runtime refused to execute.

**What made it small.** Three probes against a real `StateGraph` overturned the
assumption behind the deferral: (1) an interrupting branch does not cancel its
siblings — a slow sibling's write was present in state *at the pause*; (2) a
partial `Command(resume={id: value})` resolves one branch and leaves the rest
cleanly pending, so `__interrupt__` is itself the queue; (3) the SDK already
exposes `interrupts` (plural), documented for `Send()` fan-out. The change is
therefore mostly a deletion.

**Impact.**

- `backend/src/harness/subagent_dispatch.py` — `stage_size` guard and `_PARALLEL_HITL_NOTE` removed; new `_tag_payload` stamps `call_id`/`agent`/`agent_id` (overwrite, not `setdefault` — dispatch identity is fact, payload identity is claim); `subagent.hitl_pause` log replaces `subagent.hitl_in_parallel_stage_skipped`.
- `backend/src/harness/supervisor.py` — `_stage_size` dropped from the `Send` payload and `stage_size` from `run_subagent_node` / `invoke_subagent`.
- `frontend/components/chat/Chat.tsx` — reads `stream.interrupts`; resume keyed by `Interrupt.id` (bare-value fallback retained); new `InterruptQueueBanner` when >1 pending.
- `backend/tests/test_hitl_dispatch.py` — the parallel-skip test is replaced by three `Send`-fan-out tests: sibling completes during the pause, two asks queue and drain by id, and concurrent asks keep their own identity (adversarial: both interrupt with the *same* payload, so only dispatch-side stamping can tell them apart).

Locked invariants preserved: ADR-0001 unaffected (the panel still narrates *how*); the ADR-0012 interrupt bridge is unchanged — only its parallel guard is gone; no schema change; `checkpoint_ns = sub:<name>:<call_id>` isolation unchanged.

**Classification.** Refactor — 2 backend + 1 frontend source files, no migration, no topology change.

**Verification.** Backend 98 passed / 42 skipped; frontend 11 passed; `tsc` clean; ruff clean on changed files.

**Deferred (still relevant).** Answers remain sequential — simultaneous cards
would need cross-resume client state and invite contradictory answers.
`ASK_USER_BATCH_CAP` stays per dispatch, so an N-subagent stage can ask up to N
batches in a turn. Strict lock-config-per-thread replay is still deferred. (The
`agent.version_snapshot_failed` import bug noted here originally was fixed the
same day — see the entry above.)

### 2026-08-29 — Four bug fixes: drift detection, cold-load tool chips, HITL timing

**Change.** Four defects found in a bug hunt over the supervisor / dispatch /
activity path, fixed with regression tests.

1. **`agent_configs.version` now bumps on every sub-resource mutation.** Six
   routes — `attach_skill`, `detach_skill`, `add_agent_mcp`, `remove_agent_mcp`,
   `attach_tool`, `detach_tool` — dropped the subagent cache
   (`invalidate_subagent`) without bumping `version`. A running thread therefore
   picked up new skills/MCPs/tools on its next dispatch while
   `thread_agent_versions` still saw no drift, so `ConfigDriftBanner` never
   rendered. All nine sub-resource routes now call
   `_bump_agent_version_if_exists`.
2. **`_ensure_version_snapshot` returns the locked version, not the current
   one.** Its memo was a `set`, and the hit path returned `current_version` — so
   every dispatch after the first reported the *current* version into
   `agent_config_version`, the LangSmith `version:` tag and trace metadata, and
   skipped the drift check entirely (`agent.version_drift` could fire at most
   once per thread per process). The memo is now `dict[(thread, agent) → int]`,
   bounded and oldest-first evicting (thread metadata in Postgres remains the
   source of truth, so eviction is safe), and drift is re-checked on every hit.
3. **Cold-load tool chips render again.** `subagent_dispatch._project_message`
   emits each transcript message under **`role`**; `activityReducer`'s
   `extractToolsFromTranscript` read `type`, so it matched nothing and always
   returned `[]`. Live chips (custom-event channel) were unaffected, but after a
   reload, thread switch, or time-travel every subagent row showed zero tools.
   The reducer now reads `role` (tolerating `type`). The existing test fixture
   used `type` too, which is why the suite stayed green — corrected.
4. **`duration_ms` survives a HITL pause.** `run_subagent_node` re-runs from the
   top on resume, so its local `t0` restarted and the panel reported only the
   leg after the user's last answer. Start time is now keyed by the plan's
   deterministic `call_id` in `_dispatch_started_at` (bounded), created once and
   dropped on completion — an interrupt deliberately leaves it in place.

**Why.** (1) and (2) are the two halves of drift detection; both were dark, so
the shipped guarantee DEFERRED.md states as *"we know when drift happens"* did
not hold, and the `agent.version_drift` log it names as the trigger for building
strict replay was effectively unreachable. (3) and (4) are user-visible wrong
output in the Activity Panel.

**Impact.**

- `backend/src/harness/control_plane/agents.py` — six `_bump_agent_version_if_exists` calls; helper docstring now states the rule for all sub-resources.
- `backend/src/harness/subagent_dispatch.py` — `_snapshotted` set → bounded dict; new `_memoise_snapshot` / `_warn_if_drifted`.
- `backend/src/harness/supervisor.py` — new `_dispatch_started_at` / `_dispatch_start`; `run_subagent_node` uses and clears it.
- `frontend/components/chat/activityReducer.ts` — `extractToolsFromTranscript` reads `role`.
- Tests: new `backend/tests/test_version_snapshot.py` (5); `test_supervisor_query.py` +3 timer tests; `test_routes.py` + `test_sub_resource_attach_detach_bumps_version`; `activityReducer.test.ts` fixture corrected + 3 cold-load tests.

Locked invariants preserved: no schema change; ADR-0001 still holds (the reducer
projects tool *calls* only, never answer text); lock-config-per-thread strict
replay stays deferred — this restores the drift *warning*, not historical replay.
DEFERRED.md's "Schema hooks (already present)" claim is now actually true.

**Classification.** Tweak — four localised fixes, no migration, no topology change.

**Verification.** Backend 96 passed / 42 skipped; frontend 11 passed; `tsc`
clean; ruff clean on changed files. The frontend regressions were confirmed to
fail against pre-fix source. **The six version-bump route assertions are
Postgres-gated and remain unrun** — Docker was unavailable and a local
Postgres could not start in the sandbox — so that fix is verified by inspection
only.

### 2026-08-28 — Documentation reconciled to v1.10 (no code change)

**Change.** A doc-only pass. The body of this file still described the **v1.0**
topology — supervisor as a `create_agent` ReAct loop with `transfer_to_<name>`
tools — which its own changelog had recorded as replaced back in v1.1. The
Topology diagram, "Inside one subagent", the component-selection table, "Wiring
pattern", "Parallel and sequential", and "HITL — how it works" were rewritten to
the shipped system; the Implementation plan is now explicitly marked historical.
Alongside: `README.md`'s status block moved v1.5 → v1.10 (v1.6–v1.10 and the
memory server were entirely missing), `DEFERRED.md`'s baseline was reordered and
its v1.9 entry added, `CLAUDE.md` was rewritten (it still read "Design locked at
v1.0, implementation pending"), `AGENTS.md` became a symlink to it, and
`HOW_TO_RESUME.md` was deleted.

**Why.** Version state had been duplicated across five files and four had
drifted. The failure was concrete, not cosmetic: `DEFERRED.md`'s plans cited
`subagent_as_tool._ensure_version_snapshot`, `make_transfer_tool`, and
`SubagentCard.tsx` — all deleted — so three deferred items would have started
from a false premise, and `HOW_TO_RESUME.md`'s setup instructions
(`cp .env.example .env`) could not work at all after ADR-0010.

**Impact.** No code change beyond one stale docstring in `tools/defaults.py`
(it claimed user-configurable sub-sub-agents were "deferred to v1.5"; they
shipped in v1.5). Structurally, single-sourcing is now enforced by convention:
this changelog is declared authoritative, `README.md` and `CLAUDE.md` say so and
carry summaries only, and the deleted resume doc is replaced by a pointer-only
section in `README.md`.

**Classification.** Tweak — documentation only.

### 2026-08-27 — OpenAI reasoning models routed to the Responses API

**Change.** `model_registry.build_chat_model` now `setdefault`s
`use_responses_api=True` for OpenAI models matching
`_OPENAI_RESPONSES_ONLY_PREFIXES` (`gpt-5.` dotted point releases, plus any
`codex` model). A per-agent `model_params` value still overrides it. Alongside
it, message-content extraction was hardened for block-list content: a shared
`_message_text()` in `subagent_dispatch.py` (used by both the subagent's final
answer and the transcript projection) and a reorder of the flatten-before-strip
in `threads.py`'s title generation.

**Why.** OpenAI rejects function tools on `/v1/chat/completions` for these
models unless reasoning is switched off entirely — *"Function tools with
reasoning_effort are not supported for gpt-5.6-luna in /v1/chat/completions"*
(observed live, 400 on every subagent dispatch). Every model the harness builds
is tool-bound — the supervisor to its router schema, subagents to the deepagent
toolset — so Chat Completions is simply unusable for them, and disabling
reasoning would throw away the reason to pick the model. langchain-openai
carries its own narrower prefix list and auto-routes only the `*-pro` variants,
so anything newer than the installed version lands on Chat Completions and
400s.

The Responses path returns `AIMessage.content` as a list of typed blocks rather
than a string (`output_version="responses/v1"`; even `v0` keeps a list). The old
`str(content)` fallback would have spliced a Python repr into the user-facing
answer and into downstream stage tasks via `_splice_dependencies` — a silent
corruption, worse than the 400 it replaced. Hence the extraction hardening
lands in the same change.

**Follow-on: structured output is now pinned to a non-streaming call.** New
`model_registry.structured_output(model, schema)` wraps
`with_structured_output` after `model_copy(update={"disable_streaming": True})`;
the router, memory extraction, and the generate route all go through it.
LangGraph attaches a streaming callback handler to every node, so `ainvoke`
silently took the streaming path — and on the Responses API that branch is
broken for nested Pydantic schemas. langchain-openai hands the class to the
SDK when not streaming (`to_strict_json_schema` recurses correctly), but when
streaming it converts `model_json_schema()` itself and force-sets
`strict=True` without adding `additionalProperties: false` to `$defs` entries
or filling their `required`. OpenAI rejects it: *"Invalid schema for
response_format 'PlanLLM': In context=(), 'additionalProperties' is required to
be supplied and to be false."* Verified locally by diffing the constructed
request payload with streaming on and off. Streaming a structured result buys
nothing — every caller awaits the fully-parsed object — so this is disabled for
all providers rather than special-cased for OpenAI. The supervisor's own
`model` stays streaming; only the router's copy is pinned.

**Impact.** No schema change. Non-dotted `gpt-5` / `-mini` / `-nano` and the
o-series stay on Chat Completions, where they already work with tools.
Reasoning blocks are dropped from extracted text, consistent with ADR-0001.
Under strict mode every schema field becomes `required`, so the router now
always emits `depends_on_stages` (as `[]` when unused) instead of omitting it.

**Known limitation.** The prefix tuple is a name heuristic and will go stale the
same way langchain's did. This is *transport*, not provider resolution, so
ADR-0009 is not violated — but the durable fix is a catalog column on `models`
(precedent: migration 006's `deployment` / `base_url` for Ollama) letting the
user pick the transport when adding the model. Follow-up, not v1.10.

**Classification.** Tweak — one overridable default in the model registry, plus
defensive content extraction.

### 2026-07-18 — Ollama context window default (`num_ctx` = 16384)

**Change.** `model_registry.build_chat_model` now `setdefault`s `num_ctx=16384`
for Ollama models (new `_OLLAMA_DEFAULT_NUM_CTX`). A per-agent `model_params`
value still overrides it.

**Why.** Ollama ignores a model's trained context and defaults `num_ctx` to a
small value (commonly 4096), and `num_ctx` is *input + output combined*. Our
subagents are deepagents with a large system prompt; at 4096 the prompt starves
generation and a tool-result turn can truncate the system prompt off the front —
the model then reverts to a generic reply (observed live with `gemma4:e4b`:
called `ask_user` fine, then deflected instead of recommending). 16384 fits the
prompt + a tool exchange with room to answer, at modest VRAM cost.

**Impact.** All Ollama agents get the larger window unless they set their own
`num_ctx`. Slightly higher VRAM per loaded model. No schema change.

**Classification.** Tweak — one overridable default in the model registry.

### 2026-07-17 — v1.10: HITL interrupt bridge (ask_user + tool-approval actually resume)

**Change.** `harness.subagent_dispatch.invoke_subagent` gained an *interrupt
bridge*. Previously it drove each subagent with a fresh
`{"messages": [HumanMessage(task)]}` on every entry and never threaded a
`Command(resume=...)` back down — so a subagent `interrupt()` (`ask_user` or
tool-approval) escaped the imperative `astream` as a node error and could never
be resumed. Now the node reads the subagent's persisted state
(`build.graph.aget_state`) to tell fresh-vs-resume, surfaces a pending
`Interrupt` to the frontend via a **supervisor-level `interrupt(pending.value)`**
(same payload shape the cards already render — no frontend change), and
resume-drives the subagent with `Command(resume=decision)` under its
`sub:<name>:<call_id>` namespace, looping for multi-approval. The `Send` payload
gains `_stage_size`.

**Why.** `ask_user`/HITL was marked shipped (ADR-0007/0008) but only ever
validated via the Test-panel preview path (`build_transient` + `GraphInterrupt`
capture), which never resumes. A user forcing a small Ollama model onto a
specialist made it call `ask_user`, exposing that resume through the real
dispatch was never implemented. Not override-specific.

**Impact.** Single-subagent-stage HITL works end-to-end. Parallel-stage HITL is
deferred (DEFERRED.md): an interrupt inside a parallel stage makes the subagent
stop with a graceful note (nested mid-run resume isn't reliable), so parallel
stages don't dangle or loop. New integration test drives a supervisor thread to
an `ask_user` interrupt and resumes it.

**Classification.** Refactor — dispatch-seam change; no supervisor
state-schema change, no topology change. See
[ADR-0012](docs/adr/0012-hitl-resume-through-imperative-dispatch.md).

### 2026-07-16 — v1.9: Memory extraction uses the user's default model

**Change.** The memory extractor's LLM call moved from the memory server
(OpenAI-only, gated on `OPENAI_API_KEY`) into the harness
(`harness.memory_extract`, via `model_registry`) so it runs on the user's
**default catalog model** — any provider. The memory server now exposes
`prepare_extraction` (guards + cursor slice + current facts) and
`apply_extraction` (insert + supersede; still the confidence authority); the
harness runs the LLM between them via `memory_client.trigger_extract`. No
provider key crosses the MCP wire.

**Why.** After the DB-first refactor `OPENAI_API_KEY` became optional, so the
OpenAI-only extractor silently no-op'd — memories stopped being extracted. The
user wanted extraction to use their configured default model. Amends ADR-0006.

**Impact.** Embeddings (similarity recall) still use OpenAI — extraction is now
model-agnostic, recall is not. The legacy in-process `extract_now` stays for the
deferred document path / non-harness MCP clients.

**Classification.** Refactor — cross-service seam change (prepare/apply split);
no schema change.

### 2026-07-16 — v1.9: Frontend-driven model config (setup.sh minimal; catalog enforced)

**Change.** `scripts/setup.sh` no longer prompts for provider/model/API-key or
calls `setup_cli apply` — it only provisions the DB (create all tables via
migrations) + prompts once for the LangSmith key (the sole boot secret the
langgraph-api runtime demands) + an optional memory-embeddings key. All model
configuration moved to the frontend **Settings → Models & keys** modal: pick a
provider, enter model id + API key, **Test** (live ping via new
`POST /providers/{provider}/test`), then **Save** into the `models` table. New
`harness.provider_probe` (async validators + Ollama tag lister), new
`POST /providers/{provider}/available-models` route, and `ModelCreate`/`ModelUpdate`
gain `deployment` + `base_url`. Ollama models carry a **local/cloud** deployment
(migration 006): local uses the host Ollama, cloud a remote base_url + optional
key; `model_registry.build_chat_model` resolves the exact `(provider, model)`
row for the right endpoint. Agent creation, the test panel, and the supervisor
model are **hard-enforced** against the enabled catalog
(`model_registry.is_enabled`).

**Why.** The owner wanted setup to only create the backend and everything about
models/keys managed in the app, with a Test button and per-model Ollama
local/cloud. LangSmith stays a one-time prompt because the runtime reads it from
env at boot, before the frontend exists.

**Impact.** First boot has an empty catalog; the user adds a model in Settings
before agents/supervisor work (`seed_default_agent` skips until then). Extends
v1.8; builds on ADR-0009 / ADR-0010.

**Classification.** Refactor — additive migration 006 + endpoints + enforcement;
no topology change.

### 2026-07-16 — v1.8: DB-first configuration (zero-dotenv, encrypted keys, skills in DB)

**Change.** Configuration moved out of `.env` and into Postgres. New `models`
table (provider catalog + Fernet-encrypted API keys) and `app_settings` table;
new `harness.crypto`, `harness.app_config`, `harness.model_registry`,
`harness.setup_cli`, `harness.skill_import` modules; new `/models` +
`/providers/{p}/key` control-plane routes. `agent_mcp_servers.auth_secret_ref`
(env-var name) → `auth_token_encrypted`. Skills moved DB-only: `skills.body` +
`skill_assets` table, `folder_path` dropped, `skill_loader` rewritten as a DB
reader with a pure `build_skill_bundle`. `.env` / `.env.example` /
`load_dotenv()` removed; boot-only secrets now live in a setup.sh-generated
`docker-compose.override.yml`. `scripts/setup.sh` inverted to provision the DB
first, then write config via `python -m harness.setup_cli apply`.

**Why.** Config was triangulated across `.env`, provider-prefix heuristics, and
a static catalog that drifted. The owner asked for a fully DB-driven,
model-agnostic app where keys are entered once and stored (encrypted) in the DB,
with no `.env` dependency. See [ADR-0009](docs/adr/0009-models-and-secrets-in-postgres.md),
[ADR-0010](docs/adr/0010-zero-dotenv-db-first-setup.md),
[ADR-0011](docs/adr/0011-skills-storage-db-only.md).

**Impact.** Overturns two v1.0 locked decisions (secrets-as-env-refs;
skills-filesystem-source-of-truth) — explicitly authorized. Provider resolution
is now a DB lookup via `model_registry`, not a name prefix. The supervisor fails
with "run scripts/setup.sh" if its model isn't in the catalog. Existing installs
upgrade by re-running `./scripts/setup.sh`.

**Classification.** Refactor — additive schema (migrations 004–005) + one-time
skill backfill; caller sites rewired; topology unchanged.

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

### 2026-07-16 — Provider-choice setup: verified keys + supervisor model bootstrap

**Change.** `scripts/setup.sh` no longer hard-requires an Anthropic key. It asks which model provider powers the harness (Anthropic / OpenAI / Ollama), collects only that provider's key, **verifies it with a live API ping before anything slow runs** (Anthropic `GET /v1/models`, OpenAI `GET /v1/models`, LangSmith `GET /api/v1/sessions?limit=1`; Ollama is checked via `GET /api/tags` with an offer to `ollama pull` the chosen model), and writes `HARNESS_SUPERVISOR_MODEL` into `.env` (Haiku 4.5 / `gpt-4o-mini` / the chosen Ollama model). Backend-side, supervisor model resolution becomes: **UI choice (`user_supervisor_settings`) > `HARNESS_SUPERVISOR_MODEL` env > seeded default** — the env var applies only while the DB row still holds the migration-seeded `claude-haiku-4-5-20251001`, so a `/settings` PATCH permanently wins. Ollama-backed supervisors (and the thread-title model) now pass `base_url = OLLAMA_BASE_URL`, fixing a latent bug where the supervisor would have dialed `localhost:11434` inside the container.

**Why.** Self-setup evaluation (docs/reviews/2026-07-16) — the two highest-friction install failures were (a) forcing an Anthropic account on users who wanted OpenAI or local Ollama, and (b) key validity discovered only after the ~10-minute first build as a cryptic runtime crash. Validating up front with a green tick turns both into instant, actionable prompts.

**Impact.**

- `scripts/setup.sh` — provider menu, `check_http_auth` validator (0 = 200, 1 = 401/403 → re-prompt, 2 = inconclusive → warn and continue), `require_verified_key` / `optional_verified_key`, Ollama reachability + pull flow, `HARNESS_SUPERVISOR_MODEL` write, re-run re-verifies existing keys.
- `backend/src/harness/config.py` — `BOOTSTRAP_SUPERVISOR_MODEL` constant + `resolve_supervisor_model(stored)` helper encoding the precedence rule.
- `backend/src/harness/supervisor.py` — `_load_supervisor_settings` applies the resolver; `init_chat_model` passes `base_url` for Ollama-provider supervisors (parity with `subagent_factory._build_model`).
- `backend/src/harness/control_plane/settings.py` — `GET /settings/supervisor` reports the *effective* model so the UI shows what actually runs.
- `backend/src/harness/control_plane/threads.py` — `_title_model` honours `HARNESS_SUPERVISOR_MODEL` first (an OpenAI/Ollama-only install titles threads with the provider it has), then the existing key-based fallbacks.
- `backend/tests/test_config.py` — 4 tests for the precedence rule.
- `README.md` — quick start, provider-keys, and supervisor-model sections rewritten around the choice flow.

Locked invariants preserved: `claude-haiku-4-5-20251001` remains the seeded default and the recommended path; `user_supervisor_settings.supervisor_model` remains the per-user override surface (env is bootstrap-only sugar in front of it); no schema change; env-var-only secrets unchanged.

**Classification.** Tweak — no migration, no topology change; one setup-script rewrite plus a resolution helper threaded through three call sites.

**Deferred (still relevant).** Non-interactive installs still default to Anthropic when `HARNESS_SUPERVISOR_MODEL` is unset. If the user PATCHes the supervisor model back to exactly the seeded default, the env override re-engages (accepted edge). Routing-quality guardrail for small Ollama supervisor models (structured-output `PlanLLM` reliability) is untested — candidate for the LangSmith routing eval.

### 2026-07-16 — Default agent + agent-form defaults follow the provider choice

**Change.** The install-time provider preference now flows into agent creation, in two places. (1) **First-boot seed:** on lifespan startup (after migrations), `harness/seed.py::seed_default_agent()` inserts a `general-assistant` agent iff the owner has zero agents — provider + model from `default_provider_and_model()` (i.e. `HARNESS_SUPERVISOR_MODEL`, falling back to the seeded Haiku default), routing-friendly description, `subagent_enabled=TRUE`. Gated by `HARNESS_AUTOSEED_AGENT` (default `true`; set `false` once you've curated agents — same semantics as the memory-server's `MEMORY_AUTOSEED_IF_EMPTY`). Seeding never fails the boot (logged warning on error). (2) **Agent form:** `GET /providers` marks the chosen provider `is_default: true` with `default_model` (also moved to `models[0]`, covering custom Ollama models absent from the static catalog); the new-agent form pre-selects that provider/model instead of hardcoded `anthropic`/Haiku, without clobbering touched fields.

**Why.** Follow-through on the provider-choice setup (previous entry): an OpenAI- or Ollama-only install previously booted into an empty roster and a form defaulting to a provider with no key. Now first boot lands on a working agent on the provider the user actually configured — the "empty-state cliff" fix from the 2026-07-16 self-setup evaluation.

**Impact.**

- `backend/src/harness/config.py` — `default_provider_and_model()` (maps model name → `Provider`-enum value).
- `backend/src/harness/seed.py` — new module: idempotent default-agent seed (`ON CONFLICT (owner_id, name) DO NOTHING`).
- `backend/src/harness/control_plane/app.py` — lifespan calls `seed_default_agent()` after migrations.
- `backend/src/harness/control_plane/settings.py` — `/providers` entries gain `is_default` / `default_model`; default model reordered to `models[0]`.
- `frontend/lib/control-plane.ts` — `ProviderInfo.is_default?` / `.default_model?`.
- `frontend/components/agent-form/AgentForm.tsx` — new-agent defaults from the `is_default` provider, applied only while the provider/model fields are untouched.
- `backend/tests/test_config.py` — 4 tests for the provider/model pair; `backend/tests/test_routes.py` — `/providers` default-flag test.

Locked invariants preserved: agents remain plain `agent_configs` rows (the seed is deletable/editable like any user-created agent, versioned per lock-config-per-thread); `/providers` change is additive (existing consumers unaffected); no schema change.

**Classification.** Tweak — one additive module, one additive endpoint field, one form default. No migration, no topology change.

**Deferred (still relevant).** The seed re-appears if the user deletes every agent while `HARNESS_AUTOSEED_AGENT` stays `true` (documented, memory-server parity). A richer first-run wizard (guided key status → create-agent flow in the UI) remains the fuller fix per the self-setup evaluation.

---

### 2026-09-13 — Composer refocus + working "New chat" (tweak)

Two chat-shell defects, both one root cause each.

1. **Caret lost after every answer.** The composer `<textarea>` is `disabled`
   while a run streams, and a disabled element is blurred by the browser — it
   was never refocused, so the next message needed a click first.
   `Composer.tsx` now refocuses on the `disabled → enabled` edge only (a
   mount-time focus would pop the soft keyboard on the PWA).

2. **"New chat" did nothing while a thread was open.** A brand-new thread takes
   its URL from `window.history.replaceState` in `Chat.onThreadId`, which
   rewrites the address bar without moving the Next router — the rendered tree
   is still `app/chat/page.tsx`. A `<Link href="/chat">` click therefore
   resolved to the segment already mounted and changed nothing, which is why it
   only worked after first opening some other thread. Fixed with a
   `harness:new-chat` window event (same pattern as `harness:thread-created` /
   `harness:thread-deleted`): `Chat` listens and detaches `useStream` by
   clearing `activeThreadId` — the SDK's own `stream.clear()` on any threadId
   change, `undefined` included, is what empties the transcript (`StreamManager.clear`
   also aborts the in-flight reader, so a mid-run New chat cannot leak tokens
   into the empty transcript; the server-side run is left to finish, exactly as
   it is when you navigate to another thread). The handler no-ops on a real
   `/chat/[threadId]` route — there the Link is a genuine segment change, and
   rewriting history would eat the back-button entry. `router.replace` was
   rejected for the replaceState path: it would flip the route segment mid-run
   and remount `Chat`.

**Files.** `frontend/components/chat/Composer.tsx`,
`frontend/components/chat/Chat.tsx`,
`frontend/components/admin/AdminShell.tsx` (New button + the same stale-tree
no-op on deleting the active thread), `frontend/components/admin/CommandPalette.tsx`,
`frontend/vitest.config.ts` (automatic JSX runtime, so `.tsx` tests work),
`frontend/components/chat/__tests__/Composer.test.tsx` (new).

**Classification.** Tweak — no schema change, no topology change.

---

### 2026-09-13 — Chat autoscroll (tweak)

The chat pane had no autoscroll of any kind: sending a message, or watching an
answer stream in, left the newest content below the fold until you scrolled by
hand. `Chat.tsx` now pins the scroll container to the bottom.

- **`useLayoutEffect`, not `useEffect`** — the scroll has to land in the same
  frame the tokens paint, or the transcript visibly jumps.
- **Instant, not smooth** — a smooth scroll restarted on every streamed chunk
  never arrives.
- **`stickRef` gate** — following stops the moment the user scrolls more than
  80px off the bottom, so scrolling up to re-read something is not yanked back
  by the next token. Re-armed on send, on thread switch and on new chat, which
  are the three moments the bottom is unambiguously where you want to be.
- Deps are `messages`, `interruptPending` and `activity.timelines` (the
  memoized map, not the hook's fresh-every-render return object).

**Files.** `frontend/components/chat/Chat.tsx`.

**Classification.** Tweak — one component, no schema or topology change.

---

### 2026-09-13 — Activity Panel: tool calls become expandable rows (tweak)

Tool calls rendered as `JSON.stringify(args)` truncated to 80 characters inside
a pill, with the full string only as a `title` tooltip — unreadable, and the
interesting half was usually the half that got cut. There was no way to expand
one.

Reworked to follow the AI Elements `Tool` / `ToolHeader` / `ToolInput` anatomy
(the pattern the LangChain frontend docs point at for tool-call rendering):

- `ToolChip` now carries the **raw `args`** rather than a pre-stringified
  preview — a JSON blob cannot be split back into labelled rows.
- New exported `toolArgRows(args)` in `activityReducer.ts` flattens a call's
  arguments into `{ key, value, block }` rows: scalars inline, objects and
  arrays pretty-printed and flagged `block` for a `<pre>`. A non-object arg
  (some tools send a bare string) becomes a single `input` row instead of being
  dropped.
- `ActivityPanel` renders each call as a native `<details>` — collapsed shows
  the tool *name* and a parameter count, never the arguments; expanded shows
  the labelled rows. Native disclosure, so it is keyboard-accessible and holds
  no state.
- `.rf-toolstrip` is therefore a **column** of rows, not a wrapped strip of
  pills. The `.rf-tool-chip` rules and the already-dead `.rf-tool-spinner` are
  gone.
- `.rf-child-task` (sub-sub-agent sub-task) clamps to two wrapped lines instead
  of one ellipsised line.

**Inputs only.** Tool outputs stay out of the panel — they are answer text by
another name, and ADR-0001 keeps the panel on the *how*.

**Files.** `frontend/components/chat/activityReducer.ts`,
`frontend/components/chat/ActivityPanel.tsx`, `frontend/app/globals.css`,
`frontend/components/chat/__tests__/activityReducer.test.ts` (+3 tests).

**Classification.** Tweak — two components and a stylesheet, no schema change.

---

### 2026-09-13 — Activity Panel shows the ask_user exchange, and the brief expands (tweak)

The panel narrated that a specialist had *paused to ask* but never what it
asked or what you answered — once the card was dismissed the exchange that
shaped the answer left no trace. The specialist's brief was clamped to two
lines with no way to read the rest.

**The data was already on the wire.** `_emit_asked_event` has always streamed
`questions` and `_emit_responded_event` the `answers`; `useActivityStream`
coerced the former down to `questions.length` and dropped the latter entirely.
No backend change.

- `SubagentAskedUserEvent` now carries `questions: AskUserQuestion[]` (was
  `questionCount`), `SubagentUserRespondedEvent` an optional `answers`. Both
  types are reused from `lib/control-plane` rather than redeclared.
- New `AskRow` on `SubagentRow.asks` — a **list**, matched on `request_id`:
  `ASK_USER_BATCH_CAP` is one batch per *dispatch*, so a parallel stage
  interleaves several rows' asks and arrival order proves nothing.
- The ask/answer overlay is applied across **every** turn, not only the active
  one. The rest of the live overlay is deliberately active-turn-scoped, but the
  answers exist *only* in those events, so scoping them there made the real
  answer show during the run and downgrade to a bare "answered" the instant
  `final_emitted` closed the turn. `call_id` is unique per dispatch, so the
  cross-turn lookup is unambiguous.
- The transcript fallback moved out of the `subagent_finished` handler to after
  that overlay — running it first duplicated every ask, since a `request_id`
  hashes the questions while the transcript's key is the tool-call id.
- `ask_user` is filtered out of the tool rows (like `task`/`DELEGATION_TOOL`):
  the questions render as prose, not twice with a parameters dump.
- `.rf-sa-thought` — the brief is a `<details>` clamped to two lines closed and
  full open. One `<summary>`, so the text exists once.
- The `__skip__` / `other` sentinels are a protocol contract with
  `harness.tools.ask_user` and now live once, in `lib/control-plane.ts`
  alongside `askAnswerLabel` and `coerceAskQuestions` — the card and the panel
  both call them. Three copies of the sentinels meant a backend rename could
  break the panel's skip rendering while the card kept working.

**Known limit — the Q&A is session-scoped.** Neither half survives a reload.
The reply was never in the transcript (`_project_message` strips message
content on purpose), and the questions cannot be recovered from it either:
they live in the `ask_user` tool call's `args`, and `_cap_args` truncates
those to 200 characters — an ask_user payload never fits. A first cut did try
that fallback and rendered an ask with zero questions as an empty bordered
box; it is gone, along with the `ask_user` parameters row, which is the same
truncated JSON. Live custom events are the only source. Durability belongs in
the backend, not in a frontend salvage of a deliberately lossy projection.

**Files.** `frontend/components/chat/activityReducer.ts`,
`frontend/components/chat/useActivityStream.ts`,
`frontend/components/chat/ActivityPanel.tsx`,
`frontend/components/chat/AskUserCard.tsx`, `frontend/lib/control-plane.ts`,
`frontend/app/globals.css`,
`frontend/components/chat/__tests__/activityReducer.test.ts` (+4 tests),
`frontend/components/chat/__tests__/askAnswer.test.ts` (new, 3 tests).

**Classification.** Tweak — frontend only, reading fields already streamed. No
schema change, no backend change.

---

### 2026-09-13 — The ask_user exchange becomes durable (refactor)

The Activity Panel showed a past turn's rationale, agents, briefs, timings and
tool names — all durable in `activity_log` — but an ask read as "a specialist
paused to ask something", with neither the questions nor the answers. Both
existed only in live custom events, which die with the browser session.

**Why the transcript cannot carry it.** DEFERRED.md's original plan for this
assumed it could. ADR-0001's slimming made that untrue: `_project_message`
strips message content (the answers) and `_cap_args` caps tool args at 200
chars, which an `ask_user` payload always exceeds (the questions). A
frontend-only attempt produced an ask with zero questions, rendered as an empty
bordered box.

**What shipped.** A durable `subagent_asked_user` entry in `activity_log`:

- `invoke_subagent` collects each resolved exchange at the HITL bridge
  (`_record_ask`). Gated on `payload["type"] == "ask_user"` — a tool approval is
  not a question with an answer. Deduped on `request_id`, because the node
  re-runs from the top on every resume leg and a replayed `interrupt()` returns
  its cached decision without pausing.
- `_dispatch_return` writes them between `subagent_started` and
  `subagent_finished`, so the frontend reducer sees them in causal order and the
  row already exists.
- `normalise_answer_entries` was lifted out of `_emit_responded_event` and is
  now shared by the live event and the durable entry — the two must agree on
  what "picked nothing" looks like, and a second copy is how they stop agreeing.
- `answers: None` (not `[]`) when the resume payload was not an answer set at
  all, kept distinct from "answered nothing".
- Frontend: `SubagentAskedUserEntry` joins the `ActivityLogEntry` union, the
  reducer builds `SubagentRow.asks` from it, and the live overlay dedupes
  against it on `request_id`. `isActivityLogEntry` had to learn the new kind or
  the entry was filtered out before reaching the reducer.

**Not done, deliberately.** The answers are *not* also appended to
`SupervisorState.messages` as a synthetic HumanMessage. That was the other
candidate; it would break the documented "only `chitchat` and `emit_final`
append here" invariant and change the next turn's router input. Held as a
separate product decision.

**Files.** `backend/src/harness/subagent_dispatch.py`,
`backend/src/harness/supervisor.py`, `backend/src/harness/models.py`,
`backend/src/harness/tools/ask_user.py`, `backend/tests/test_ask_user.py`
(+4 tests), `frontend/components/chat/activityReducer.ts`,
`frontend/components/chat/useActivityStream.ts`,
`frontend/components/chat/__tests__/activityReducer.test.ts` (+2 tests),
`DEFERRED.md`.

**Classification.** Refactor — four backend modules and two frontend ones, one
additive event kind on an existing append-only channel. No migration.

---

### 2026-09-13 — ADR-0015 proposed: reasoning in the Activity Panel (plan only)

The owner asked to see the model's own reasoning, and to see it for past
sessions. `DEFERRED.md` already carried a plan ("Reasoning Stream"); its trigger
has fired and two parts of it do not survive contact with what we have since
learned.

[ADR-0015](docs/adr/0015-reasoning-in-the-activity-panel.md) amends it:

- **Store, don't stream.** The original design was custom events accumulated
  into a frontend field. Those die with the browser session — the exact failure
  the `ask_user` Q&A work hit a few hours earlier. Reasoning becomes a durable
  `subagent_reasoning` entry in `activity_log`, written by `_dispatch_return`
  alongside `subagent_asked_user`. Live events, if any, are liveness only.
- **Hard 4 KB per-dispatch budget**, head-retained with a `[truncated]` marker
  and a flag the panel can show. `activity_log` is cumulative and re-sent on
  every `values` event; raw reasoning there would recreate exactly the cost
  `_project_message` was written to remove. LangSmith keeps the full trace.
- **`nostream` is an open question, not a sequencing detail.** The old plan said
  to configure `thinking` "before applying the `nostream` tag", conflating model
  config with a stream filter. Whether a `nostream`-tagged model's reasoning
  blocks reach `_emit_message_chunk` is empirical, and gates implementation: a
  one-hour spike before any schema work. If they do not arrive, capture moves to
  the returned `AIMessage.content_blocks` in `invoke_subagent` — which suits a
  store-not-stream design better anyway.

Confirmed against the LangChain docs: Anthropic `thinking` blocks and OpenAI
`reasoning` summaries are both normalised to a `content_blocks` entry of type
`"reasoning"`, so the capture surface is real.

**Status.** Proposed, awaiting sign-off. **No code written.**

**Files.** `docs/adr/0015-reasoning-in-the-activity-panel.md` (new),
`DEFERRED.md`.

---

### 2026-09-13 — Empty-chat examples scroll as two opposing marquee rows (tweak)

The example cards now drift: two rows, the top travelling left and the bottom
right, roughly two cards visible per row.

- **Pool deepened.** `/generate/chat-examples` asks for 4 per agent (capped at
  16 total) instead of one, so the loop does not read as three cards repeating.
  Per agent rather than a flat total, so one agent cannot crowd out the rest.
  Near-duplicate prompts are dropped case-insensitively — two similar cards are
  obvious when they scroll past together.
- **The loop is a doubled track.** Each row renders its items twice and the
  animation travels exactly one copy's width, so the wrap lands on an identical
  frame. The second copy carries `aria-hidden` and `tabIndex={-1}`: a screen
  reader should hear each example once, and tabbing should not walk through
  phantoms.
- **A short pool is repeated before splitting**, because a track narrower than
  its row reads as broken rather than as a loop. Rows are dealt alternately, not
  split down the middle, so both mix agents.
- **Cards are a fixed width** (`clamp(210px, 58vw, 320px)`), not a percentage:
  the track is `max-content`, so a percentage would resolve against a width the
  children themselves determine.
- **Hover and focus pause the row**, or a card could not be read, let alone
  clicked. `prefers-reduced-motion` stops the animation entirely — screen-wide
  drift is exactly what that setting is for — leaving the cards parked and
  usable.

**Honest limit.** "Infinite" here is a looping pool of up to 16, drafted once
per empty chat. Genuinely endless would mean refetching on a timer — a model
call every minute on an idle screen — which was not built.

**Files.** `backend/src/harness/control_plane/generate.py`,
`frontend/components/chat/ChatChrome.tsx`, `frontend/app/globals.css`,
`frontend/components/chat/__tests__/EmptyHero.test.tsx` (8 tests).

**Classification.** Tweak — one component, one stylesheet, one prompt change.

---

### 2026-09-13 — Empty-chat cards are generated example queries (tweak)

Supersedes the entry below, from an hour earlier. That one replaced four
fictional agents with the owner's real ones — correct data, wrong shape: a grid
of agent name + description reads as an entry gate to the agents, not as
something to ask.

The cards are now **example queries**, one per enabled agent, drafted by
`POST /generate/chat-examples`:

- The endpoint reads the roster itself (name + description) rather than taking
  it from the request, so a client cannot ask us to describe agents it does not
  own. Structured output on the owner's default model, same `_generate` helper
  the agent-prompt and skill drafts use. Examples naming an agent that is not on
  the roster, or duplicating one, are dropped — a card that routes nowhere is
  worse than one fewer card.
- **It fails soft**, unlike the other two routes in that module. Those are
  user-clicked and surface a toast; this fires on opening a chat, so any error
  returns `[]` and the area is simply blank. An error banner on every new chat
  would be worse than no cards.
- **Drafted fresh per empty chat, deliberately** (owner's call, made with the
  cost stated): a model call and a visible wait each time, against always
  matching the current roster and descriptions. Skeleton cards cover the wait.
- **Clicking prefills the composer** rather than sending — you can edit the
  wording first — and binds the thread to the agent the example was written
  for, since the route chip locks once the thread has a message. The prefill is
  keyed on a `seq` counter, not the text: clicking the same card twice after
  clearing the box has to refill it.
- Zero agents still says so and links to `/agents`; `agentsLoaded` still
  prevents that claim from flashing during the fetch.

**Files.** `backend/src/harness/control_plane/generate.py`,
`frontend/lib/control-plane.ts`, `frontend/components/chat/ChatChrome.tsx`,
`frontend/components/chat/Chat.tsx`, `frontend/components/chat/Composer.tsx`,
`frontend/app/globals.css`, `frontend/components/chat/__tests__/EmptyHero.test.tsx`
(6 tests), `frontend/components/chat/__tests__/Composer.test.tsx` (+1).

**Considered and rejected:** an `example_prompts` column on `agent_configs`,
authored once and AI-draftable. Cheaper at runtime and editable, but the owner
chose freshness over the migration.

**Classification.** Tweak — one additive route, three frontend components. No
schema change.

---

### 2026-09-13 — Empty-chat suggestions come from the real agent list (tweak, superseded above)

`EmptyHero` advertised four hardcoded agents — an Engineer, an Analyst, a
Researcher and a Writer — none of which exist in any install. On a first boot
with an empty catalog it promised four specialists and routed to nobody.

- The cards are now built from `/agents` (the same enabled-only list the route
  chip uses): agent name as the title, its description underneath, "No
  description yet." when it has none. The footer counts them.
- **They are clickable now.** `.rf-suggest` has always had `cursor: pointer` and
  a hover lift while being an inert `<div>` — the same promise-nothing
  affordance [ADR-0014](docs/adr/0014-direct-to-agent-mode.md) found on the
  route chip. Clicking binds the thread to that agent, through the existing
  `onRouteChange`. Suppressed on an already-bound thread, which shows only its
  own agent.
- **Zero agents now says so**, with a link to `/agents`, instead of four
  fictional ones.
- `agentsLoaded` distinguishes "you have none" from "the fetch hasn't answered",
  which otherwise flashed "No agents yet" on every new chat.

**Files.** `frontend/components/chat/ChatChrome.tsx`,
`frontend/components/chat/Chat.tsx`, `frontend/app/globals.css`,
`frontend/components/chat/__tests__/EmptyHero.test.tsx` (new, 4 tests).

**Classification.** Tweak — two components and a stylesheet, no schema change.

---

### 2026-09-13 — Marquee hover clipping + the brief stops echoing the request (tweak)

Two things the rebuild surfaced.

**1. The hover border was being cut off.** `.rf-marquee` uses `overflow: hidden`,
and CSS has no overflow-x-only — a hidden axis forces the other to `auto`, so
the clip applies vertically too. The cards sit flush against the row, so
`.rf-suggest:hover`'s 1px lift and its border were clipped along the top and
bottom edges. Fixed with `padding-block: 4px; margin-block: -4px`: the clip box
gets room, the row occupies the same space.

**2. The panel's brief was quoting the user back at themselves.** The line under
a subagent row is the **brief** — the task the router wrote for that specialist —
not the model's reasoning. On a simple single-agent turn with nothing to
clarify, the router routinely passes the request through unchanged, so a card
headed "Thought for 8.4s" showed the user their own sentence and called it
thinking.

- The line is now labelled `BRIEF`. Unlabelled prose under that header invites
  exactly the wrong reading.
- `isEchoOfRequest` drops it when it is the request verbatim, compared on
  letters and digits only so punctuation and casing cannot keep an echo on
  screen. Deliberately equality, not containment: a brief that includes the
  request *plus* routing detail (`MISSING: era, genre`) says more than the
  request and stays.
- `Chat` passes the preceding user message down for that comparison, and for
  nothing else.

**The model's actual reasoning is still not shown** — that is
[ADR-0015](docs/adr/0015-reasoning-in-the-activity-panel.md), proposed and not
built. This change stops the panel implying otherwise.

**Files.** `frontend/app/globals.css`,
`frontend/components/chat/ActivityPanel.tsx`,
`frontend/components/chat/Chat.tsx`,
`frontend/components/chat/__tests__/askAnswer.test.ts` (+3 tests).

**Classification.** Tweak — two components and a stylesheet.

---

### 2026-09-13 — Answers are structured, and the markdown is actually styled (tweak)

A long comparison came back as an undifferentiated run of bolded lines. Two
causes, one on each side.

**The stylesheet had almost nothing in it.** `.markdown` styled paragraphs,
lists, links, inline code and `pre` — and stopped. So:

- **No heading rules at all.** An agent that structured its answer with `##`
  got the browser default: a bold run of body text with stock margins. A
  well-organised reply rendered as flat as a disorganised one. Now a real
  scale, `h1`/`h2` with a hairline rule, `h4`–`h6` as small caps.
- **`remark-gfm` has always been on, so tables parsed — and rendered with no
  borders, padding or alignment**, which reads as broken text rather than as a
  table. Now bordered, zebra-striped, and scrolling inside their own box so a
  wide one cannot push the bubble sideways.
- Blockquotes, `hr`, `del`, GFM task lists, nested-list spacing and list
  markers: all previously browser defaults.
- A bold lead-in at the start of a line (`**Why it fits:** …`) — how models
  label the fields of a structured answer — gets a muted colour so the labels
  can be skimmed down the left edge. Purely typographic, so a paragraph that
  merely happens to start bold looks deliberate rather than wrong.

**Nothing told the models any of that existed.** `OUTPUT_FORMAT_INSTRUCTIONS`
is appended to every subagent by `build_subagent`, last, so it sits nearest the
answer being written. It describes what the surface renders — headings for
multi-section answers, tables for three-or-more-way comparisons, bold labels
for repeated fields, and *match the formatting to the length* — and it does not
prescribe tone or content.

**It is explicitly subordinate to the agent's own prompt.** An agent authored to
reply in one plain sentence, or to emit JSON, must keep doing that; the block
says so in its own last line, and a test asserts that line exists.

**Files.** `backend/src/harness/subagent_factory.py`,
`backend/tests/test_output_format_instructions.py` (new, 3 tests),
`frontend/app/globals.css`.

**Classification.** Tweak — one prompt block and one stylesheet. No schema, no
topology change. Note it does change every agent's output shape, which is the
point; revert by dropping the one append line.

---

### 2026-09-13 — The route menu was transparent; now it pops (tweak)

The route chip's dropdown rendered see-through: a border and a drop shadow
around nothing, with the composer's placeholder and the page behind it reading
straight through the options.

**Cause: `background: var(--bg-raised)` — and `--bg-raised` is defined
nowhere.** An undefined custom property with no fallback resolves to the
property's initial value, which for `background-color` is `transparent`. It
looked like a z-index problem and was not one. Now `var(--bg-elev)`, this
theme's raised surface, the same one the composer and the activity rows use.
Checked the rest of the stylesheet for other orphaned variables: this was the
only one.

**And it now animates, both ways.** The menu is always mounted and toggled by a
`data-open` attribute rather than conditionally rendered. Conditional rendering
buys an entry animation and an instant, jarring close — unless you hold a second
piece of state open purely to run the exit. One CSS transition handles both
instead: opacity plus a scale from `transform-origin: bottom left`, so it grows
out of the chip it belongs to rather than appearing whole. `visibility` carries
the closed state, which keeps the items out of the tab order and the
accessibility tree without `inert`, and its transition is delayed by the
duration of the fade so the menu does not vanish mid-animation. The items rise
in behind the panel on a capped stagger, and the chevron rotates.

`prefers-reduced-motion` drops all of it to a near-instant opacity change.

**Files.** `frontend/app/globals.css`,
`frontend/components/chat/RouteChip.tsx`,
`frontend/components/chat/__tests__/RouteChip.test.tsx` (new, 5 tests).

**Classification.** Tweak — one component and a stylesheet.

---

### 2026-09-13 — Brief chevron rotation origin; every chat-home link works (tweak)

**1. Expanding the brief threw its chevron into the paragraph.**
`.rf-sa-thought > summary` is `display: flex` with the default
`align-items: stretch`, which made the arrow a **full-height** flex item — so
`rotate(90deg)` spun the glyph about the centre of a five-line box and landed it
in the middle of the text. Collapsed at two lines the offset was small enough to
read as intentional, which is why it shipped. Fixed with
`align-items: flex-start` plus a fixed 9px box on the arrow, so the glyph sits
on the first line whatever the brief's length and rotating it cannot nudge the
text beside it.

**2. The logo did nothing while a fresh thread was open** — the same stale-tree
no-op as the "New" button: a thread's URL comes from `history.replaceState`, so
the rendered tree is still `app/chat/page.tsx` and a `<Link href="/chat">`
resolves to the segment already mounted.

Rather than a fourth copy of `window.dispatchEvent(new CustomEvent(...))`, the
event name and its dispatcher now live once in **`lib/chat-nav.ts`**
(`NEW_CHAT_EVENT`, `announceNewChat`). Every site that navigates to `/chat` uses
it: the rail logo, the New button, the topbar back button, the ⌘K palette entry,
the **mobile bottom-nav Chat tab** (same bug, never reported), the drift banner,
and the delete-active-thread path. `Chat` listens via the same constant.

**Files.** `frontend/lib/chat-nav.ts` (new), `frontend/app/globals.css`,
`frontend/components/chat/Chat.tsx`,
`frontend/components/chat/ConfigDriftBanner.tsx`,
`frontend/components/admin/AdminShell.tsx`,
`frontend/components/admin/BottomNav.tsx`,
`frontend/components/admin/CommandPalette.tsx`.

**Classification.** Tweak — one new two-export module, no schema change.

---

### 2026-09-13 — v1.13 Reasoning in the Activity Panel: capture + rendering (refactor)

The model's own reasoning now appears under the subagent that produced it, per
[ADR-0015](docs/adr/0015-reasoning-in-the-activity-panel.md). **Off for every
agent** until switched on.

**The spike that gated this** (`tests/test_nostream_reasoning_reach.py`)
answered the open question and simplified the design. `nostream` gates only the
model-level callbacks — `on_chat_model_start` refuses to register the run, so
`on_llm_new_token` and `on_llm_end` no-op. But `on_chain_end`, which fires when
the *node* finishes, emits every `BaseMessage` in the state update with **no
`nostream` check**, so the finished `AIMessage` reaches the dispatch carrying
its `content_blocks`. Two things follow: the existing tool chips were never
token-live either (one event per node completion), and reasoning arrives
already whole — exactly what a store-not-stream design wants.

**Schema.** `008_agent_reasoning.sql` adds `reasoning_enabled BOOLEAN NOT NULL
DEFAULT FALSE` and `reasoning_budget INTEGER` to `agent_configs`. Additive;
`version` bumps on PATCH like any other field, so lock-config-per-thread is
untouched.

**Config is applied to the built model, not through `model_params`.**
`sanitize_model_params` whitelists generation controls precisely so a per-agent
setting cannot reach a transport key (ADR-0009 amendment); widening it here
would reopen what it was narrowed to close. `_apply_reasoning` sets the
attribute on the instance, the same technique the `nostream` tag already uses.
Anthropic gets `thinking={"type": "enabled", "budget_tokens": n}` **and a
`max_tokens` bump** — the budget is spent inside `max_tokens`, so the default
cap below it is an immediate API error, not a shorter answer. OpenAI gets
`reasoning={"effort", "summary"}`; without asking for the summary the blocks
come back empty. Providers with no verified mapping log a warning and do
nothing rather than guessing at a kwarg and failing the dispatch.

**Capped at 4 KB per dispatch**, head-retained with a `…`. `activity_log` is
cumulative for the life of the thread and re-sent on every `values` event — the
same cost `_project_message` was written to eliminate. LangSmith keeps the full
trace.

**ADR-0001.** Reasoning is a different content-block type from the answer and
never appears in the `emit_final` bubble, so it duplicates nothing. It renders
collapsed, scrolling inside its own box. If a future change finds itself putting
`type: "text"` blocks into `activity_log`, that is answer text and is forbidden.

**Not in this pass: the agent-form UI.** `reasoning_enabled` is settable only
via `PATCH /agents/<id>`, so the capture path can be proven on one agent before
the form work lands. `DEFERRED.md` records the remainder.

**Files.** `backend/migrations/008_agent_reasoning.sql` (new),
`backend/src/harness/models.py`, `backend/src/harness/control_plane/agents.py`,
`backend/src/harness/subagent_factory.py`,
`backend/src/harness/subagent_dispatch.py`,
`backend/src/harness/supervisor.py`,
`backend/tests/test_nostream_reasoning_reach.py` (7 tests),
`frontend/components/chat/activityReducer.ts`,
`frontend/components/chat/useActivityStream.ts`,
`frontend/components/chat/ActivityPanel.tsx`, `frontend/app/globals.css`,
`frontend/components/chat/__tests__/activityReducer.test.ts` (+3 tests).

**Classification.** Refactor — additive migration, five backend modules, four
frontend ones.

---

### 2026-09-13 — Reasoning toggle in the agent form (tweak)

Completes ADR-0015. `reasoning_enabled` was API-only so the capture path could
be proven on one agent first; it now has a switch.

- **"Show reasoning"** and a **thinking-budget** field, the budget shown only
  while the switch is on. Blank budget = provider default; under 1024 is
  refused inline with the Save button disabled, rather than failing at dispatch
  on a thread the user has already started.
- **Gated on `providers[].supports_reasoning`**, new on `/providers` and derived
  from `subagent_factory.REASONING_PROVIDERS` — the same set `_apply_reasoning`
  branches on. Restating the mapping in the frontend would let the form offer a
  toggle the dispatch ignores, which is worse than not offering it: the UI would
  claim a capability the run does not have. A route test asserts the two agree.
- **The flag is forced off on save for an unsupported provider.** Switching an
  agent from Anthropic to Ollama otherwise leaves it saved as on and silently
  inert. The rule lives in `agent-form/reasoning.ts` — extracted so it and the
  string-to-number budget conversion are testable without mounting the form.

**Files.** `backend/src/harness/subagent_factory.py` (exported
`REASONING_PROVIDERS`), `backend/src/harness/control_plane/settings.py`,
`backend/tests/test_routes.py` (+2 tests, DB-gated),
`frontend/lib/control-plane.ts`,
`frontend/components/agent-form/AgentForm.tsx`,
`frontend/components/agent-form/reasoning.ts` (new),
`frontend/components/agent-form/__tests__/reasoningPayload.test.ts` (new, 4 tests).

**Classification.** Tweak — one additive response field, one form section.

---

### 2026-09-13 — Fix: reasoning was silently off, the loader never selected it

The toggle saved, the panel was wired, the migration ran — and reasoning never
appeared, because `_load_agent_full` selects an **explicit column list** and the
two new columns were not in it. `cfg.get("reasoning_enabled")` returned `None`,
`_apply_reasoning` was never called, and nothing anywhere logged a thing.

That is the failure mode of an explicit column list: adding a column to the
schema, the API and the UI leaves the read path silently behind, and the feature
is off with no error to follow.

- The list is now `_AGENT_COLUMNS`, a named constant, with
  `test_agent_config_columns.py` asserting every key `_compile` reads is in it.
  A future column that repeats this mistake fails a test instead of shipping.
- `POST /agents/test` builds its config dict by hand and so under-supplied the
  same keys. Reasoning stays **off** there on purpose — the test panel has no
  Activity Panel, so it would be captured nowhere and billed anyway — but it is
  now stated rather than omitted, since `build_transient` requires every key the
  loader returns.
- `_apply_reasoning` gained direct tests: the Anthropic `max_tokens` headroom
  (the budget is spent *inside* `max_tokens`, so a cap below it is an API error,
  not a shorter answer), the 1024 floor, that a generous existing `max_tokens`
  is left alone, and that an unsupported provider returns False so the caller
  logs `reasoning_unsupported` rather than the user being left to wonder.

**Also corrected:** an existing thread *does* pick up a changed agent config.
`build_subagent` always loads the current row and rebuilds when `version`
changes; the thread's snapshot is recorded for the drift warning only, since
historical replay is still deferred. Earlier advice in this session to "start a
new chat" to see reasoning was wrong.

**Files.** `backend/src/harness/subagent_factory.py`,
`backend/src/harness/control_plane/agents.py`,
`backend/tests/test_agent_config_columns.py` (new, 2 tests),
`backend/tests/test_nostream_reasoning_reach.py` (+4 tests).

**Classification.** Tweak — a bug fix in the read path plus its regression test.

---

### 2026-09-13 — Fix: OpenAI reasoning needs the Responses transport

Reasoning was enabled, logged as enabled, and produced nothing on OpenAI —
permanently. Two faults in `_apply_reasoning`, both from setting `reasoning`
and stopping there:

1. **Summaries exist only on `/v1/responses`.** Chat Completions never returns
   reasoning content: an o-series model reasons internally and the tokens are
   simply not in the response. The harness routes OpenAI to Chat Completions
   unless the model *name* forces Responses
   (`model_registry._prefers_responses_api`, scoped to `gpt-5.` and codex), so
   an `o3` agent sat on the one transport that cannot return what was being
   asked for. Enabling reasoning now sets `use_responses_api = True`.
2. **Only some OpenAI models reason at all.** Sending `reasoning` to `gpt-4o`
   is an API error, so an agent left on a non-reasoning model would have broken
   every dispatch it made rather than quietly doing without.
   `_OPENAI_REASONING_PREFIXES` gates it — a name heuristic carrying the same
   caveat as its neighbour in `model_registry`, kept deliberately narrow
   because a model wrongly included 400s the dispatch while one wrongly
   excluded only logs `reasoning_unsupported`.

Anthropic was unaffected: `thinking` works on its single transport.

**Files.** `backend/src/harness/subagent_factory.py`,
`backend/tests/test_nostream_reasoning_reach.py` (+3 tests).

**Classification.** Tweak — one function, no schema change.

---

### 2026-09-13 — Fix: reasoning capture read the wrong source

Reasoning produced `blocks=0` on every dispatch with the flag applied, the
model correct (`gpt-5.6-luna`) and the transport correct. The capture point was
wrong.

`_collect_reasoning` hooked `_drive`'s messages stream and collected nothing.
Reading the subagent's **final messages** instead produced `blocks=2,
chars=819` on the next run, same agent, same model.

**Why the stream path was empty is not established, and the first explanation
given here was wrong.** It claimed LangGraph's node-end emitter drops
nested-graph messages unless the stream asks `subgraphs=True`. A follow-up
spike failed to reproduce that: with a one- and a two-level nest the message
still surfaced once at `ns=()`, carried up by the outer node's own
`on_chain_end`. The hypothesis is withdrawn rather than left standing as fact.

What justifies `_reasoning_from_messages` is not a diagnosis of the stream path
but that it does not depend on stream semantics at all: the returned state
carries every message the subagent produced, with no emitter, dedupe set or
namespace gate in between. ADR-0015 listed it as the fallback; it should have
been the first choice on those grounds alone, and the ADR is amended to say so.

**It also means reasoning cannot appear mid-run** — it is read when the dispatch
ends. Consistent with store-not-stream and with `nostream`, but the panel does
stay quiet during a long dispatch and fill in at the end.

`subagent.reasoning_captured` now also logs `block_kinds` — the content-block
types actually seen — which separates "the provider withheld the summary" from
"we looked in the wrong place". That distinction cost several rebuilds to
establish by elimination.

**Files.** `backend/src/harness/subagent_dispatch.py`,
`backend/tests/test_nostream_reasoning_reach.py` (rewritten against the new
API), `docs/adr/0015-reasoning-in-the-activity-panel.md`.

**Classification.** Tweak — one function moved, one log field added.

---

### 2026-09-13 — Reasoning fills in during the dispatch, not only at the end

Reasoning appeared all at once when a dispatch finished, because it was read
off the subagent's final state. On a 36-second turn the panel sat empty and
then filled.

**A spike settled whether a live path was even possible**, and corrected the
earlier ones: previous spikes used hand-rolled `StateGraph`s, but the thing we
run is `create_deep_agent`. Built against the real topology — a deepagent with a
scripted model returning reasoning plus a tool call, streamed exactly as
`_drive` streams it — the messages channel **does** carry reasoning, one event
per model call, each at the moment it happens.

(That leaves the earlier production run where the identical stream carried
nothing still unexplained. Which is why the live path is additive only.)

- `_emit_reasoning_chunk` emits a `subagent_reasoning` custom event whenever a
  streamed message carries reasoning blocks, deduped on message id.
- **The event is cumulative, not a delta.** That makes it idempotent and
  interchangeable with the durable `activity_log` entry: the reducer replaces on
  both, so a replayed or duplicated event cannot double a thought up, and the
  live and durable paths cannot disagree.
- It respects the same 4 KB budget, so the live view can never show more than
  the turn will keep.
- **The durable record is unchanged** — still read from the final state at
  dispatch end. Per ADR-0015 the live event is an optimisation, never the
  record. If the stream carries nothing, as it did in that one production run,
  the panel behaves exactly as it did before rather than regressing.

**Files.** `backend/src/harness/subagent_dispatch.py`,
`backend/tests/test_nostream_reasoning_reach.py` (+3 tests),
`frontend/components/chat/activityReducer.ts`,
`frontend/components/chat/useActivityStream.ts`,
`frontend/components/chat/__tests__/activityReducer.test.ts` (+3 tests).

**Classification.** Tweak — one additive event on an existing channel.

---

### 2026-09-13 — Instrument the live event path

Neither live reasoning nor live tool chips reach the panel in production, while
a spike against the real `create_deep_agent` topology shows the messages
channel carrying both. Source-reading has now produced two wrong explanations
for this, so the next step is measurement rather than a third.

Three things can be false independently and look identical from the UI: there
is no `writer`; the stream yields no `messages` payloads; or payloads arrive and
carry nothing to emit. `subagent.live_stream` now logs all three per dispatch —
`writer_available`, `messages`, `tool_events`, `reasoning_events` — and both
emitters return an emitted-count instead of `None` so the last two are real
counts rather than inferences.

**Files.** `backend/src/harness/subagent_dispatch.py`.

**Classification.** Tweak — diagnostics only, no behaviour change.

---

### 2026-09-13 — Live narration moves to the `values` channel

Measurement finally pinned the live path down: `writer_available=true`,
**`messages=0`**. The custom-event writer was never the problem — the nested
`build.graph.astream` yields no `messages`-mode events in production at all,
which is why live tool chips never worked either, long before reasoning existed.

**Four spikes failed to reproduce it**: a bare graph, a one-level and a
two-level nest, the real `create_deep_agent`, that same agent with our
`checkpoint_ns` set, and that same call made from *inside* an outer graph's
node. All yielded messages normally. The production behaviour is still
unexplained, and two previous attempts to explain it from source were both
wrong.

So stop hunting and narrate from a channel that demonstrably arrives.
`final_state` is built from `values`, and the answer has always worked — so
`values` is reaching us. `_emit_tool_calls_from_state` and
`_emit_reasoning_from_state` now run on each `values` payload.

`values` is the **whole** subagent state each superstep, not a delta, so both
emitters are full re-scans and must be idempotent — `seen_tool_call_ids` (which
already existed for the old path) and a seen-message-id set do that, and the
reasoning emitter stays silent when a superstep added nothing so a long tool
loop does not push an identical event every step.

The `messages`-mode emitters are left in place and still counted. If that
channel ever starts delivering, the events are identical and deduped by the
same sets.

**Files.** `backend/src/harness/subagent_dispatch.py`,
`backend/tests/test_nostream_reasoning_reach.py` (+4 tests).

**Classification.** Tweak — same events, different source channel.
