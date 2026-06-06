# Manix — Personal Agent Harness

A self-hosted multi-agent platform: spin up domain-specific AI agents (movie
recommender, fitness coach, research assistant, …) by configuring a model,
system prompt, skills, MCP servers, and tools — all from a NextJS frontend.
A single supervisor agent fronts every conversation and routes to one or more
of your subagents based on the query.

## Install

```bash
git clone <this repo> manix && cd manix
make setup          # checks Docker, writes .env, prompts for keys, launches
```

`make setup` walks you from a clean clone to a running stack at
**http://localhost:3000** — it checks Docker, scaffolds `.env`, prompts for the
required keys, and brings the containers up. On first boot a ready-to-use
`assistant` agent is seeded automatically, so you can start chatting right away.

Prerequisites, the manual path, and the no-Docker dev setup are in
[Quick start](#quick-start-docker--recommended) below. Run `make doctor` any
time to preflight your environment (Docker, keys, ports, Ollama).

**Status:** **harness v1.7 shipped** — router-plan-dispatch supervisor with
parallel/sequential stage fan-out, persisted activity timeline, typed
inter-stage data channel, user-configurable sub-sub-agents, an inline Test
panel, and **batched Ask-User HITL** (chip-card clarifications). Plus a
**standalone memory MCP server** (`apps/memory-server/`) for long-term
semantic facts + episodic document memory. Single-user (solo mode);
multi-tenant schema in place so flipping it later is additive.

For the full design + design changelog, read `ARCHITECTURE.md`. For
postponed scope, read `DEFERRED.md`. Don't implement anything in
`DEFERRED.md` without explicit intent.

### Current status / next phase

**Shipped (harness v1.0 → v1.7):**
- v1.0 — initial scaffold, supervisor + deepagent subagents, HITL,
  PostgresSaver, control plane, NextJS admin + chat
- v1.1 — router-plan supervisor: structured `PlanLLM` (sequential ×
  parallel stages), `Send`-based fan-out, direct `invoke_subagent`
  dispatch (no `transfer_to_*` tool indirection), isolated
  `checkpoint_ns = sub:<agent>:<call_id>` per subagent run
- v1.2 — persisted subagent transcripts in the activity log (transcript
  capped at 120 msgs / 4k chars per msg)
- v1.3 — activity timeline UI: per-turn grouping (router_decided →
  final_emitted), in-progress shimmer, expandable subagent rows with
  tool-call visibility (the panel narrates the *how*, never the *what* —
  ADR-0009)
- v1.5 — sharper orchestration (three PRs): inline Test panel
  (`POST /agents/test`) for unsaved-config one-shot runs; user-configurable
  sub-sub-agents (`agent_sub_subagents` table + `sub-agents` tab); typed
  inter-stage data channel (`stage_outputs` reducer + `depends_on_stages`
  on `TaskSpecLLM`, with server-side splicing of upstream outputs into
  downstream task bodies)
- v1.6 — Ask-User HITL: builtin `ask_user` tool on every subagent, rendered
  as an inline chip-card via `interrupt(...)`; teaches agents to ask
  sparingly (ADR-0007)
- v1.7 — batched Ask-User: 1–3 chip-shaped questions per call in one
  round-trip (ADR-0008); router routes preference-refinement turns back to
  the owning specialist
- Lock-config-per-thread snapshot + drift warning is live (the full
  historical replay table is still deferred — see `DEFERRED.md`)

**Shipped (memory, parallel track — Steps 1 / 2 / 6):**
- Standalone **memory MCP server** (`apps/memory-server/`, FastMCP + Starlette
  on `:8765`, bearer auth) — its own `memory` database on the shared Postgres
- Tier 2 `semantic_facts` (user-global + agent-scoped, confidence +
  supersession) and Tier 3 `document_interactions` (pgvector similarity)
- In-process extractor (OpenAI structured output) fired fire-and-forget at
  the tail of every supervisor turn; harness recalls a profile block into
  chitchat. ADRs 0001/0002/0004/0006; Step 5 (doc-feedback UI) deferred.

**Next phase (deferred — see `DEFERRED.md` for plans + triggers):**
- Reasoning Stream — per-agent opt-in extended-thinking blocks
  surfaced in the Activity Panel (ADR-0009 sanctioned path)
- Semantic-search-then-delegate routing (`find_agent` + `transfer_to_agent`)
- `@agent-name` direct addressing as an escape hatch
- Strict lock-config-per-thread: `agent_config_versions` history table
  + historical replay (snapshot+warn already shipped)
- HITL via LangChain v1 `HumanInTheLoopMiddleware` (today: custom
  per-tool interrupt wrapper)
- Memory Step 5 — in-chat document-upload + feedback-chip UI (the Tier-3
  tools already exist; the UI driver is parked)

**Deferred to v2 / future:** per-step subagent drill-down for time
travel, NextAuth + subscriptions, pluggable secret backend, cloud deploy.

---

## Stack at a glance

| Layer | Choice |
|---|---|
| Orchestration | Router-plan-dispatch supervisor (`langgraph.StateGraph`) over `deepagents` subagents |
| Provider abstraction | `init_chat_model` (Anthropic / OpenAI / Google / Ollama) |
| Persistence + time travel | `PostgresSaver` (one shared instance — non-negotiable for HITL) |
| MCP integration | `langchain-mcp-adapters` per agent |
| Backend runtime | LangGraph Server (production runtime image `langchain/langgraph-api`) + custom HTTP routes (Starlette via `langgraph.json#http`) |
| Frontend | NextJS 15 App Router + `@langchain/langgraph-sdk/react` (`useStream` with `fetchStateHistory: true` for branching) |
| DB | `pgvector/pgvector:pg16` — two logical DBs: `harness` (checkpoints + control plane) and `memory` (facts + doc interactions) |
| Long-term memory | Standalone memory MCP server (`apps/memory-server/`) — semantic facts + episodic docs; OpenAI embeddings + extraction |
| Pub/sub | Redis 7 — required by the production runtime to stream output from background runs |
| Observability | LangSmith from day one + structlog JSON |
| Deploy | Docker Compose, local-only for v1 (containers are cloud-ready) |

---

## Layout

```
.
├─ ARCHITECTURE.md       # full design, diagrams, rationale, design changelog
├─ CLAUDE.md             # project memory for Claude Code
├─ CONTEXT.md            # domain glossary
├─ DEFERRED.md           # postponed scope (DO NOT silently implement)
├─ HOW_TO_RESUME.md      # runbook for picking the project back up
├─ docker-compose.yml
├─ .env.example          # backend env template
├─ backend/              # Python via uv — the harness (LangGraph Server)
│  ├─ pyproject.toml
│  ├─ langgraph.json     # graph + http app registration
│  ├─ migrations/        # 001_init, 002_sub_subagents, 003_ask_user
│  ├─ src/harness/
│  │  ├─ supervisor.py             # router-plan-dispatch StateGraph
│  │  ├─ router_prompt.py          # PlanLLM / TaskSpecLLM + router prompts
│  │  ├─ subagent_factory.py       # build_subagent(id) → deepagent
│  │  ├─ subagent_dispatch.py      # invoke_subagent (isolated checkpoint_ns)
│  │  ├─ memory_client.py          # MCP client → memory-server
│  │  ├─ skill_loader.py           # SKILL.md folder I/O + load-mode dispatch
│  │  ├─ checkpoint.py             # shared AsyncPostgresSaver
│  │  ├─ control_plane/            # /agents /skills /threads /settings (+test, sub-subagents)
│  │  └─ tools/                    # builtin catalog + ask_user + default sub-sub-agents
│  ├─ data/skills/me/              # solo user's SKILL.md folders
│  └─ tests/
├─ apps/
│  └─ memory-server/     # standalone MCP memory server (Python via uv) — ADR-0001
│     ├─ src/memory_server/{server,tools,resources,embeddings,auth,db,config,seed}.py
│     ├─ src/memory_server/{storage,extractor}/...
│     └─ migrations/     # 001_semantic_store, 002_document_interactions, 003_superseded_by
├─ ops/postgres/postgres-init.sh   # creates the `memory` db alongside `harness`
├─ docs/{adr,plans,agents}/        # ADRs 0001-0009, memory plan, agent runbooks
└─ frontend/             # NextJS via pnpm
   ├─ app/{chat,agents,skills,settings}/...
   ├─ components/{chat,admin,agent-form,skill-form,ui}/...
   └─ lib/{env,langgraph-client,control-plane}.ts
```

---

## Quick start (Docker — recommended)

You need: Docker, an Anthropic API key (default supervisor is Claude Haiku 4.5),
**a free LangSmith API key** (the production runtime image refuses to start
without one — sign up at https://smith.langchain.com).

```bash
git clone <this repo> manix && cd manix
make setup          # interactive: scaffolds .env, prompts for keys, launches
```

`make setup` checks Docker, creates `.env` from the template, prompts for the
keys that matter (LangSmith required; a provider key recommended), generates a
random memory bearer token, and offers to bring the stack up. Re-running it is
safe — it keeps values you've already set.

Prefer to do it by hand? The manual path still works:

```bash
cp .env.example .env
# Edit .env — REQUIRED:
#   - LANGSMITH_API_KEY  (free; production runtime won't boot without it)
#   - ANTHROPIC_API_KEY  (default supervisor model)
#   - OPENAI_API_KEY     (memory-server embeddings + fact extraction)
#   - MEMORY_SERVER_BEARER_TOKEN (shared harness↔memory secret; defaults to a dev token)
# Optional: GOOGLE_API_KEY.

make doctor         # optional preflight: Docker, .env, keys, ports, Ollama
docker compose up --build
```

The compose stack runs the **LangGraph production runtime image**
(`langchain/langgraph-api:3.12`), not `langgraph dev`. That's what gives you
real Postgres-backed threads/runs/checkpoints, Redis-backed run streaming,
and the canonical SDK branching primitives. First boot takes a few minutes
to pull the base image and install deps.

Services:
- **Frontend:** http://localhost:3000
- **Backend (LangGraph Server + control plane):** http://localhost:2024
  (host port 2024 → container port 8000, so `NEXT_PUBLIC_API_URL` stays
  unchanged)
- **Memory server (MCP):** http://localhost:8765/mcp (`/healthz` unauthed)
- **Postgres:** `localhost:5432` user/pass = `harness`; two databases — `harness` + `memory`
- **Redis:** internal only (no host port exposed)

First-run flow:
1. Open http://localhost:3000 — redirects to `/chat`. If a cloud provider key
   is set, Manix has already **autoseeded a general-purpose `assistant` agent**
   on first boot, so you can just start talking. (Disable with
   `HARNESS_AUTOSEED_AGENT_IF_EMPTY=false`.)
2. The empty chat doubles as an onboarding gate: with **no provider key** it
   tells you to set one; with a key but **no agents** it links you to create
   your first agent.
3. Want more / specialized agents? Go to `/agents` → **+ New agent**. Pick a
   provider whose key you set, give it a name (e.g. `movie-recommender`), a
   description (the supervisor routes on it), and a system prompt, then save.
4. Open a saved agent to attach skills / MCP servers / builtin tools.
5. Back to `/chat` → talk. The supervisor picks the right agent per message.

> **Ollama-only?** Autoseed is skipped (we can't verify at boot that a local
> model is pulled), so the onboarding gate sends you to create the agent
> yourself and pick **Ollama** in the form.

---

## Local dev (without Docker)

You need: Postgres 16 reachable, `uv`, `pnpm`, Node 20+, Python 3.12.

> **Caveat about `langgraph dev`:** the in-mem dev server is in-memory **by
> design** — it pickles state to a local directory and *ignores* the
> `PostgresSaver` baked into the graph. Use it for fast iteration on graph
> code, but: (a) thread state does not survive restarts, (b) the canonical
> branching/time-travel UX (which depends on the production runtime's
> checkpoint history) won't work end-to-end. For the full Postgres-backed
> experience, use `docker compose up`.

```bash
# Backend (in-mem; control-plane Postgres is still required)
cd backend
uv sync
DATABASE_URL=postgresql://harness:harness@localhost:5432/harness \
  uv run python -m harness.migrate
uv run langgraph dev --port 2024
```

```bash
# Frontend (new terminal)
cd frontend
cp .env.local.example .env.local
pnpm install
pnpm dev
```

Backend tests:

```bash
cd backend
uv run pytest
uv run ruff check .
uv run pyright
```

Frontend checks:

```bash
cd frontend
pnpm typecheck
pnpm lint
```

---

## Configuration

### Provider keys

Set whichever you need in `.env` (read by backend at startup):

```env
ANTHROPIC_API_KEY=...
OPENAI_API_KEY=...
GOOGLE_API_KEY=...
LANGSMITH_API_KEY=...     # optional but wired-in per design
LANGSMITH_TRACING=true
LANGSMITH_PROJECT=harness-me
```

The `/providers` endpoint reports which keys are present so the agent-create
form can mark unconfigured providers.

### Ollama

`OLLAMA_BASE_URL=http://host.docker.internal:11434` works on Mac/Windows
out of the box. On Linux, the compose file already adds
`extra_hosts: host.docker.internal:host-gateway` — make sure your firewall
lets the bridge through.

### MCP secrets

Per `ARCHITECTURE.md`, the DB stores **env-var names**, never raw secrets.
Add a token to `.env`, then reference its name from the agent's MCP form
(e.g. `EXAMPLE_MCP_TOKEN`). Restart the backend to pick up new env vars.

### Supervisor model + routing prompt

Default supervisor: `claude-haiku-4-5-20251001`. Override per-user from the
`/settings` page (writes to `user_supervisor_settings`).

---

## How the moving parts fit

```
browser ──useStream──▶ LangGraph Server ──▶ Postgres (threads + checkpoints)
                       │                 ──▶ Redis    (run-stream pub/sub)
                       │
                       ├── supervisor graph (6 nodes)
                       │     router_node ─ chitchat_node
                       │                 └ stage_runner ─Send─▶ run_subagent (×N parallel)
                       │                                          │
                       │                                          └ collect_stage ─▶ next stage
                       │                                                            └ emit_final
                       │     router emits PlanLLM { stages: list[list[TaskSpec]] }
                       │     each run_subagent runs under checkpoint_ns=sub:<name>:<call_id>
                       │
                       ├── subagents (create_deep_agent, one per agent_config)
                       │     └─ tools = builtins + MCP + always/discoverable skills + ask_user
                       │     └─ sub-sub-agents = research-agent, summarizer (+ user-configured)
                       │     └─ HITL: custom interrupt() wrapper per tool
                       │
                       ├── memory_client ──MCP──▶ memory-server (:8765)
                       │     recall profile block (chitchat) · extract_now (post-turn, fire-and-forget)
                       │     memory-server ──▶ db: memory (semantic_facts + document_interactions)
                       │
                       └── /agents /skills /threads /settings (Starlette)
```

- **Lock-config-per-thread**: editing an agent bumps `agent_configs.version`
  and busts the subagent cache. In-flight threads keep the version they
  snapshotted at first message — so time travel honestly replays the past.
- **HITL**: setting `require_tool_approval=true` on an agent wraps every
  tool with an `interrupt({type:"tool_approval", …})` gate. The frontend
  reads `stream.interrupt.value` and renders an inline approve / reject /
  edit-args card. Resume goes back as `Command(resume=…)`.
- **Time travel / message editing**: implemented via the canonical
  LangGraph SDK pattern. `useStream` is mounted with
  `fetchStateHistory: true`, so each rendered message has
  `getMessagesMetadata(msg) → { branch, branchOptions, firstSeenState }`.
  Editing a user message calls
  `stream.submit({ messages: [{...orig, content: new}] }, { checkpoint })`
  with `checkpoint = firstSeenState.parent_checkpoint`. The backend forks
  **inside the same thread** — no new thread row, no URL change. The
  original is preserved as a sibling branch; `‹ k/N ›` arrows under the
  message swap branches via `stream.setBranch(branchId)`. v1 is
  supervisor-message granularity only — per-step subagent drilldown is
  `DEFERRED.md` v2. Reference:
  https://docs.langchain.com/oss/javascript/langchain/frontend/branching-chat

---

## Common operations

```bash
# Reset everything (dev)
docker compose down -v && docker compose up --build

# Tail backend logs
docker compose logs -f backend

# psql into the harness DB
docker compose exec postgres psql -U harness -d harness

# Skill folders (filesystem source of truth)
ls backend/data/skills/me/
```

---

## Architectural workflow

When changing the design post-v1.0, follow the `production-architect`
discipline (see `CLAUDE.md`):

- **Tweak** (≤2 components, no schema change) → apply, append to a
  `## Design changelog` section at the bottom of `ARCHITECTURE.md`.
- **Refactor** (3–5 components, additive schema change) → pause, plan,
  get sign-off, update affected sections of `ARCHITECTURE.md`.
- **Rebuild** (architectural style flip / non-additive schema change) →
  explicit "this is a rebuild", restart from design phase, archive the old
  version.

Locked decisions (supervisor model, shared `PostgresSaver`, env-var-only
secrets, no separate FastAPI, etc.) live in `CLAUDE.md` and `ARCHITECTURE.md`.
Don't silently change them.

---

## Troubleshooting

**Backend exits at boot.** Check `docker compose logs backend`. The two
common causes are:
- **Missing `LANGSMITH_API_KEY`** — the production runtime image refuses to
  start without one. Set it in `.env` (free tier is fine).
- **Postgres / Redis unreachable** — the lifespan handler runs migrations +
  `PostgresSaver.setup()` first; a missing `DATABASE_URI` or `REDIS_URI`
  surfaces here.

**`/agents` returns []** but you created one. Verify the `X-Harness-User`
header matches `HARNESS_OWNER_ID` (default `me`). The frontend sends it
automatically; if you're poking with `curl`, set it.

**Supervisor refuses to call my agent.** Check `subagent_enabled = TRUE` and
the agent's `description` is informative — the router LLM picks stages off
the agent name + description list it's given in its prompt. Improve the
description, or override the routing prompt in `/settings`.

**HITL card never appears.** `require_tool_approval` must be true on the
agent (not the supervisor). Toggle it from the agent edit page.

**Ollama unreachable from container (Linux).** `extra_hosts` in
`docker-compose.yml` should fix it. If your distro's Docker is older, fall
back to `network_mode: host` on the backend service.

**Edit on a message does nothing / spawns extra thread rows in the sidebar.**
You're running `langgraph dev` (in-mem), not `docker compose up`. Branching
needs the production runtime's checkpoint history. Switch to compose.

---

## License

TBD (personal project).
