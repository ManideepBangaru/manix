# Project: Personal Agent Harness

A self-hosted multi-agent platform built on LangGraph + deepagents. Single user (solo mode) for v1, designed so that flipping it to a multi-tenant subscription model later is additive, not a rebuild.

**Status:** Implemented and shipped — **harness v1.7** (router-plan-dispatch supervisor, parallel/sequential fan-out, persisted activity timeline, user-configurable sub-sub-agents, inline Test panel, batched Ask-User HITL) plus a **standalone memory MCP server** (`apps/memory-server/`, Steps 1/2/6: semantic facts + episodic document interactions + per-turn extractor). Still solo mode.
**Source of truth:** Read `ARCHITECTURE.md` for the full design + the **Design changelog** at the bottom (the v1.1→v1.7 diff log). Read `DEFERRED.md`'s **Current shipped baseline** + postponed-scope list before touching anything that smells like it might be in scope. The "v1.0 locked decisions" section below is the *original lock* — several decisions evolved post-v1.0 (supervisor topology, memory), so check the changelog before assuming a v1.0 bullet still holds verbatim.

---

## Owner preferences (must follow)

- **Languages:** Python > Rust > Go for backend; TypeScript / NextJS for frontend
- **Python deps:** always `uv`, never bare `pip`
- **LLM stack:** LangChain ecosystem (`langchain`, `langgraph`, `langsmith`, `deepagents`) is the default for any LLM work — choosing something else requires explicit justification
- **Frontend:** NextJS App Router
- **Workflow:** system design before code. Produce **What / Why / How** structured docs with the right balance of detail. Mermaid diagrams over prose for non-trivial systems.
- **Deliverables:** full files only, no partial diffs or "fill in this section" stubs. If a file is generated, it must be complete and runnable.

---

## Stack (locked)

**Backend (Python 3.12+, managed with `uv`):**
- `langgraph` + `deepagents` for orchestration
- `langchain-mcp-adapters` (`MultiServerMCPClient`) for per-agent MCP tools
- `init_chat_model` for unified provider access (OpenAI, Anthropic, Google, Ollama)
- `langgraph.checkpoint.postgres.PostgresSaver` for checkpointing — gives time travel and persistence for free
- LangGraph Server (`langgraph build` → Docker image) as runtime
- Custom HTTP routes mounted via `langgraph.json`'s `http` field for the control plane (no separate FastAPI service)
- `langsmith` tracing wired from day one

**Frontend (Node 20+, managed with `pnpm`):**
- NextJS App Router
- `agent-chat-ui` (forked) as the chat surface
- `@langchain/langgraph-sdk/react` (`useStream`, `useThreads`)

**Memory server (`apps/memory-server/`, Python 3.12+ via `uv`):**
- Standalone MCP server (`FastMCP` + Starlette, streamable HTTP at `/mcp` on `:8765`) — NOT a LangChain graph, NOT embedded in the harness. See `ADR-0001` (memory-as-standalone-mcp-server).
- Owns long-term memory tiers: `semantic_facts` (Tier 2) + `document_interactions` (Tier 3, pgvector embeddings)
- OpenAI `text-embedding-3-small` (1536-dim) for episodic similarity; OpenAI structured-output extractor (`gpt-4o-mini` default) for fact extraction
- Bearer-token auth; owner derived from the token (solo: `MEMORY_SERVER_OWNER_ID=me`)
- The harness consumes it as a plain MCP client (`harness/memory_client.py`): `recall_user_facts` pre-model in chitchat, `extract_now` fire-and-forget post-turn

**Data:**
- One `pgvector/pgvector:pg16` Postgres container hosts **two logical databases**: `harness` (PostgresSaver checkpoints + control-plane tables) and `memory` (the memory server's `semantic_facts` + `document_interactions`)
- `redis:7` container — required by the LangGraph production runtime image

**Deploy:**
- Docker Compose, local-only for v1 — services: `postgres`, `redis`, `backend` (host `:2024` → container `:8000`), `memory-server` (`:8765`), `frontend` (`:3000`)
- Ollama reachable from backend via `host.docker.internal:11434`
- Containers are cloud-ready (no local-only assumptions baked in)

---

## v1.0 locked decisions (rationale in `ARCHITECTURE.md`)

### Topology
- **Supervisor** sits above **N user-created subagents** (each a `create_deep_agent`)
- ⚠️ **Superseded v1.1:** the supervisor is no longer a plain `create_agent` ReAct loop with `transfer_to_<name>` tools. It is an explicit `langgraph.StateGraph` (`router → chitchat | stage_runner → run_subagent ⇉ collect_stage → emit_final`); subagents are dispatched directly via `harness.subagent_dispatch.invoke_subagent` under an isolated `checkpoint_ns = sub:<agent>:<call_id>`. See ARCHITECTURE.md Design changelog (2026-05-12, Supervisor v1.1).
- Supervisor and all subagents share the same `PostgresSaver` so HITL interrupts unwind cleanly across the boundary

### Supervisor
- **Default model:** `claude-haiku-4-5-20251001` (mini-class — handles dependency reasoning for parallel/sequential delegation reliably)
- Configurable per-user via `user_supervisor_settings.supervisor_model`
- Routing prompt includes explicit examples of parallel-vs-sequential delegation

### Subagents
- Each user-created agent is a `create_deep_agent(...)` instance — gets planning (`write_todos`), virtual filesystem (`ls`/`read_file`/`write_file`/`edit_file`), and sub-sub-agent delegation built in
- Each subagent has its own configured: provider + model, system prompt, attached skills, attached MCP servers, attached builtin tools
- **Sub-sub-agents:** `research-agent` + `summarizer` ship as baked-in defaults, and (since v1.5) users can add/override per-agent helpers via the `agent_sub_subagents` table + the agent-form "sub-agents" tab. User entries override defaults on name collision.

### Parallel / sequential subagent invocation
- ⚠️ **Superseded v1.1:** no longer via `ToolNode` parallel tool calls. The router emits a structured `PlanLLM { stages: list[list[TaskSpec]] }` — outer list = sequential stages, inner list = parallel fan-out via LangGraph `Send` edges. v1.5 added a typed inter-stage data channel (`depends_on_stages` + server-side `_splice_dependencies`).
- The supervisor model still just needs to be smart enough to decide the plan; that's why we picked Haiku 4.5 over a nano-class model

### Skills
- **Anthropic-style markdown packs:** a folder containing `SKILL.md` (YAML frontmatter with `name` + `description` + `version`, then markdown body) plus optional asset files (`references/`, `scripts/`, etc.)
- **Storage:** filesystem under `backend/data/skills/<owner_id>/<skill_id>/`. Indexed by the `skills` table for metadata + lookup. Body is loaded from disk at runtime — never stored in DB.
- **Two load modes per agent assignment** (column on `agent_skills`):
  - `always` — body appended to deepagent instructions; assets preloaded into virtual filesystem
  - `discoverable` — registered as a `load_skill_<name>` tool; body + assets fetched into context only on tool invocation

### MCP integration
- Per agent: a list of MCP server URLs + auth secret refs (`agent_mcp_servers` table)
- At subagent build time, `MultiServerMCPClient` is constructed from the agent's MCP list, tools are loaded
- **Secrets are env-var refs only for v1** (e.g. `auth_secret_ref = 'OPENAI_API_KEY'`). Raw secrets in DB is forbidden.

### Auth & multi-tenancy
- **v1 = solo mode.** No login UI. `user_id = 'me'` baked in. Add NextAuth in the future.
- **Schema is multi-tenant from day one.** Every business-data table carries `owner_id`. `agent_configs` has a `visibility` enum (`private | unlisted | public`). `subscriptions` table exists but is empty in v1. Flipping to multi-user is additive — no migrations on existing tables.

### Time travel
- v1: **fork at supervisor message-boundary granularity only**
- Implementation: list with `graph.aget_state_history(thread_config)`, fork by invoking with `config={"configurable": {"thread_id": new_uuid, "checkpoint_id": old_id}}`
- Per-step subagent drill-down deferred to v2 (see `DEFERRED.md`)

### HITL (human-in-the-loop)
- Subagents call `interrupt({"tool_calls": [...]})` inside their graph when `agent_config.require_tool_approval = true`
- Interrupt bubbles up through the subagent-as-tool wrapper → supervisor's tool call → frontend stream
- Frontend renders inline approve / reject / edit-args UI under the supervisor's `transfer_to_*` call
- Resume via `Command(resume="approve")` etc. — interrupt unwinds in reverse order
- Works because supervisor and subagents share the same `PostgresSaver`

### Lock-config-per-thread
- Editing an agent config does **not** retroactively change in-flight threads
- Each thread snapshots `agent_config_version` at first message
- This protects time travel (the past actually stayed the past) and avoids surprising mid-conversation behavior changes

### Subagent registry build
- **Naive list-all** — every owned/subscribed agent is listed in the router prompt's specialist registry (no `transfer_to_*` tools post-v1.1; the router picks agents by name and dispatch is direct)
- Will swap to `find_agent` + `transfer_to_agent` semantic-search pattern when subagent count or system-prompt size justifies it (still deferred — see `DEFERRED.md`)

### Observability
- **LangSmith from day one.** Every supervisor run + subagent invocation traces. Per-agent project naming so traces are filterable.
- Structured logs via `structlog` in the backend
- One LangSmith eval dataset stub per agent kind (movie, fitness, etc.) — populated as you use them, used for routing-quality and answer-quality evals later

---

## Project structure (current)

```
.
├─ backend/                       # Python via uv — the harness (LangGraph Server)
│  ├─ pyproject.toml
│  ├─ langgraph.json              # registers supervisor graph + control-plane http app
│  ├─ src/harness/
│  │  ├─ supervisor.py            # router-plan-dispatch StateGraph (make_supervisor_graph)
│  │  ├─ router_prompt.py         # PlanLLM / TaskSpecLLM schemas + router/chitchat prompts
│  │  ├─ subagent_factory.py      # build_subagent / build_transient — create_deep_agent + caching
│  │  ├─ subagent_dispatch.py     # invoke_subagent under isolated checkpoint_ns (replaced subagent-as-tool)
│  │  ├─ memory_client.py         # MCP client to memory-server: get_user_profile_block + trigger_extract
│  │  ├─ skill_loader.py          # SKILL.md folder reader + load-mode dispatch
│  │  ├─ models.py                # Pydantic schemas + SupervisorState TypedDict (channels)
│  │  ├─ db.py                    # SQLAlchemy + asyncpg
│  │  ├─ checkpoint.py            # PostgresSaver setup
│  │  ├─ bootstrap.py             # startup: migrations + checkpoint setup
│  │  ├─ migrate.py               # tiny SQL migration runner
│  │  ├─ config.py                # env-var settings (owner, db url, memory server, langsmith, ollama)
│  │  ├─ logging_setup.py         # structlog config
│  │  ├─ control_plane/
│  │  │  ├─ app.py                # Starlette ASGI app mounted via langgraph.json#http
│  │  │  ├─ agents.py             # CRUD + /agents/test + sub-subagents + skills/mcps/tools attach
│  │  │  ├─ skills.py             # CRUD on skills + filesystem sync
│  │  │  ├─ threads.py            # list / history / title / delete-cascade / agent_versions (drift)
│  │  │  ├─ settings.py           # supervisor settings + providers + builtin-tools catalogs
│  │  │  └─ _helpers.py
│  │  └─ tools/
│  │     ├─ builtin.py            # web_search, python_exec, http_get
│  │     ├─ ask_user.py           # batched Ask-User HITL tool (interrupt-based, ADR-0007/0008)
│  │     └─ defaults.py           # default sub-sub-agents (research-agent, summarizer)
│  ├─ migrations/                 # 001_init, 002_sub_subagents, 003_ask_user
│  ├─ data/skills/me/             # solo user's skill folders
│  ├─ tests/
│  └─ Dockerfile
├─ apps/
│  └─ memory-server/              # standalone MCP memory server (Python via uv) — ADR-0001
│     ├─ src/memory_server/
│     │  ├─ server.py             # FastMCP + Starlette bearer-auth wrapper (:8765 /mcp)
│     │  ├─ tools.py              # recall_user_facts, record/recall/update doc interactions, extract_now
│     │  ├─ resources.py          # memory://user/profile
│     │  ├─ embeddings.py         # OpenAI text-embedding-3-small (1536)
│     │  ├─ storage/              # semantic.py (Tier 2 facts) + episodic.py (Tier 3 docs)
│     │  ├─ extractor/            # runner/llm/prompts — in-process fact extractor (ADR-0004/0006)
│     │  └─ auth.py db.py config.py migrate.py seed.py
│     ├─ migrations/              # 001_semantic_store, 002_document_interactions, 003_superseded_by
│     └─ scripts/verify.py        # Inspector-equivalent smoke test (--step6 gate)
├─ frontend/                      # NextJS via pnpm
│  ├─ package.json
│  ├─ app/                        # /chat, /chat/[threadId], /agents(+new/[id]), /skills(+new/[id]), /settings
│  ├─ components/
│  │  ├─ chat/                    # Chat.tsx, ActivityPanel.tsx, activityReducer.ts, useActivityStream.ts,
│  │  │                           # AskUserCard.tsx, HitlApprovalCard.tsx, MessageBubble.tsx, Composer.tsx,
│  │  │                           # ConfigDriftBanner.tsx  (time-travel is SDK-native — no rail component)
│  │  ├─ admin/                   # AdminShell.tsx, CommandPalette.tsx, TweaksProvider.tsx
│  │  ├─ agent-form/              # AgentForm, Attachments, SubSubagents, TestPanel
│  │  ├─ skill-form/              # SkillEditor.tsx (monaco)
│  │  └─ ui/                      # Field, Toast
│  ├─ lib/                        # langgraph-client.ts, control-plane.ts, env.ts, mock-data.ts
│  └─ Dockerfile
├─ ops/postgres/postgres-init.sh  # creates the `memory` database alongside `harness`
├─ docker-compose.yml             # postgres (pgvector) + redis + backend + memory-server + frontend
├─ ARCHITECTURE.md
├─ CLAUDE.md
├─ CONTEXT.md                     # domain glossary (chat-surface language)
├─ DEFERRED.md
├─ HOW_TO_RESUME.md
├─ README.md
└─ docs/
   ├─ adr/                        # 0001-0009 (two streams merged; see 0009 renumber note)
   ├─ plans/memory-architecture-plan.md
   └─ agents/                     # domain.md, issue-tracker.md, triage-labels.md
```

---

## Coding conventions

- **Python:** type hints on every function. Pydantic for external schemas, TypedDict for LangGraph state. Async by default for I/O. Structured logging via `structlog`. `ruff` for lint, `pyright` strict for type-check.
- **TypeScript:** strict mode. `zod` for runtime validation. React Server Components where reasonable. `eslint` + `prettier`.
- **Tests:** at least one happy-path test per node / route. `pytest` + `pytest-asyncio` backend, `vitest` frontend.
- **Migrations:** raw SQL files numbered `NNN_description.sql`. Applied via a tiny migration runner on backend container start.
- **Commits (when in git):** conventional commits (`feat:`, `fix:`, `chore:`, `docs:`).

---

## Common commands

```bash
# Backend
cd backend
uv sync                          # install deps
uv run langgraph dev             # local dev server with hot reload (LangGraph Studio attached)
uv run pytest                    # run tests
uv run ruff check .              # lint
uv run pyright                   # typecheck

# Frontend
cd frontend
pnpm install
pnpm dev                         # NextJS dev server on :3000
pnpm test                        # vitest
pnpm typecheck

# Memory server (standalone MCP server)
cd apps/memory-server
uv sync
uv run memory-server             # self-bootstraps (creates `memory` db, migrates, seeds), serves :8765
uv run python scripts/verify.py --step6   # Inspector-equivalent smoke test (extractor DoD gate)

# Full stack
docker compose up                # postgres (pgvector) + redis + backend + memory-server + frontend
docker compose down -v           # nuke volumes (resets BOTH harness + memory DBs)
```

---

## What NOT to do

- **Do not** implement anything in `DEFERRED.md` without explicit user request. The deferral is intentional, the rationale is documented, do not "be helpful" by sneaking it in.
- **Do not** swap `uv` for `pip`, or `pnpm` for `npm`/`yarn`, for convenience.
- **Do not** bypass the lock-config-per-thread rule. Threads snapshot agent config at first message, period.
- **Do not** put raw secrets in the database. Env-var refs only for v1.
- **Do not** skip LangSmith tracing — it's wired from day one, not bolted on.
- **Do not** use `MemorySaver` anywhere, even in dev. Always `PostgresSaver` against a Postgres container.
- **Do not** add a separate FastAPI service for the control plane. It's mounted as custom HTTP routes inside LangGraph Server.
- **Do not** rewrite or re-question locked decisions without the user explicitly asking. The architecture is locked at v1.0.

---

## Architectural workflow expectations

The owner uses skill-based design discipline (e.g., `/langchain-architect`, `/production-architect`, `/ui-craft`). When asked architectural questions:

- Restate intent before designing
- Use **What / Why / How** structure
- Diagram with Mermaid
- Get sign-off before implementation
- Classify changes as **tweak / refactor / rebuild** (see `production-architect` skill conventions)
- Maintain a design changelog when accepting changes post-lock

This applies to any future change to the v1.0 design.

---

## Agent skills

### Issue tracker

GitHub Issues on `ManideepBangaru/manix` via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default canonical vocabulary (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout — `CONTEXT.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
