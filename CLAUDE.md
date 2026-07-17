# Project: Personal Agent Harness

A self-hosted multi-agent platform built on LangGraph + deepagents. Single user (solo mode) for v1, designed so that flipping it to a multi-tenant subscription model later is additive, not a rebuild.

**Status:** Design locked at **v1.0**. Implementation pending.
**Source of truth:** Read `ARCHITECTURE.md` for the full design with rationale and diagrams. Read `DEFERRED.md` before touching anything that smells like it might be in scope — many things are intentionally postponed.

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

**Data:**
- PostgreSQL 16 — single instance holds checkpoints + control-plane tables

**Deploy:**
- Docker Compose, local-only for v1
- Ollama reachable from backend via `host.docker.internal:11434`
- Containers are cloud-ready (no local-only assumptions baked in)

---

## v1.0 locked decisions (rationale in `ARCHITECTURE.md`)

### Topology
- **Supervisor** (plain `langchain.agents.create_agent`) sits above **N user-created subagents** (each a `create_deep_agent`)
- Subagents are wrapped as `transfer_to_<name>(task: str)` tools on the supervisor
- Supervisor and all subagents share the same `PostgresSaver` so HITL interrupts unwind cleanly across the boundary

### Supervisor
- **Model resolution (2026-07-16, DB-first — ADR-0009):** the supervisor model is `user_supervisor_settings.supervisor_model`, chosen in **Settings → Models & keys** from the enabled `models` catalog. Its provider + API key are resolved from the `models` table via `harness.model_registry` — a DB lookup, never a name-prefix heuristic. There is no `HARNESS_SUPERVISOR_MODEL` env var. **The catalog is hard-enforced** (`model_registry.is_enabled`): creating/editing an agent, the test panel, and the supervisor model all reject any model not present + enabled in `models`. `setup.sh` no longer configures models — the catalog is managed entirely in the frontend (add model id + key → Test live-ping → Save). First boot has an empty catalog; add a model before agents/supervisor work. Ollama models carry a `deployment` (`local`|`cloud`) + optional `base_url` (migration 006).
- Routing prompt includes explicit examples of parallel-vs-sequential delegation

### Subagents
- Each user-created agent is a `create_deep_agent(...)` instance — gets planning (`write_todos`), virtual filesystem (`ls`/`read_file`/`write_file`/`edit_file`), and sub-sub-agent delegation built in
- Each subagent has its own configured: provider + model, system prompt, attached skills, attached MCP servers, attached builtin tools
- **Sub-sub-agents** are FIXED defaults for v1: `research-agent`, `summarizer`. Baked into the deepagent factory. User-configurable in v1.5 (see `DEFERRED.md`).

### Parallel / sequential subagent invocation
- Native — `create_agent` + LangGraph `ToolNode` execute parallel tool calls in parallel, sequential tool calls across react loop turns
- The supervisor model just needs to be smart enough to decide; that's why we picked Haiku 4.5 over a nano-class model

### Skills
- **Anthropic-style markdown packs:** a folder containing `SKILL.md` (YAML frontmatter with `name` + `description` + `version`, then markdown body) plus optional asset files (`references/`, `scripts/`, etc.)
- **Storage (DB-only — ADR-0011):** the `SKILL.md` body lives in `skills.body` and asset files in the `skill_assets` table (text-only). No filesystem, no `folder_path`, no volume mount. `harness.skill_loader` reads them; `build_skill_bundle` is a pure function over loaded skills.
- **Two load modes per agent assignment** (column on `agent_skills`):
  - `always` — body appended to deepagent instructions; assets preloaded into virtual filesystem
  - `discoverable` — registered as a `load_skill_<name>` tool; body + assets fetched into context only on tool invocation

### MCP integration
- Per agent: a list of MCP server URLs + auth secret refs (`agent_mcp_servers` table)
- At subagent build time, `MultiServerMCPClient` is constructed from the agent's MCP list, tools are loaded
- **Secrets are encrypted in the DB (ADR-0009).** MCP auth tokens live in `agent_mcp_servers.auth_token_encrypted`, encrypted with Fernet (`harness.crypto`) keyed by `HARNESS_ENCRYPTION_KEY`. Never returned by the API (write-only; responses carry `has_auth_token`). Provider API keys are the same story in the `models` table.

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
- v1: **naive list-all** — load every owned/subscribed agent as a `transfer_to_*` tool on the supervisor
- Will swap to `find_agent` + `transfer_to_agent` semantic-search pattern in v1.5 when subagent count or system-prompt size justifies it (see `DEFERRED.md`)

### Observability
- **LangSmith from day one.** Every supervisor run + subagent invocation traces. Per-agent project naming so traces are filterable.
- Structured logs via `structlog` in the backend
- One LangSmith eval dataset stub per agent kind (movie, fitness, etc.) — populated as you use them, used for routing-quality and answer-quality evals later

---

## Project structure (target — to be generated)

```
.
├─ backend/                       # Python via uv
│  ├─ pyproject.toml
│  ├─ langgraph.json              # registers supervisor graph + custom HTTP routes
│  ├─ src/harness/
│  │  ├─ supervisor.py            # build_supervisor(user_id) — dynamic registry
│  │  ├─ subagent_factory.py      # build_subagent(config) — create_deep_agent
│  │  ├─ subagent_as_tool.py      # wraps compiled subagent as supervisor tool
│  │  ├─ skill_loader.py          # SKILL.md folder reader + load-mode dispatch
│  │  ├─ models.py                # Pydantic schemas
│  │  ├─ db.py                    # SQLAlchemy + asyncpg
│  │  ├─ checkpoint.py            # PostgresSaver setup
│  │  ├─ control_plane/
│  │  │  ├─ agents.py             # CRUD on agents
│  │  │  ├─ skills.py             # CRUD on skills + filesystem sync
│  │  │  ├─ mcp.py                # CRUD on MCP server configs
│  │  │  └─ threads.py            # list / fork / delete threads
│  │  └─ tools/
│  │     ├─ builtin.py            # web_search, code_exec, etc.
│  │     └─ defaults.py           # fixed sub-sub-agents
│  ├─ migrations/
│  │  └─ 001_init.sql
│  ├─ data/skills/me/             # solo user's skill folders
│  ├─ tests/
│  └─ Dockerfile
├─ frontend/                      # NextJS via pnpm
│  ├─ package.json
│  ├─ app/
│  │  ├─ page.tsx                 # → /chat
│  │  ├─ chat/[threadId]/page.tsx # main chat (forked agent-chat-ui)
│  │  ├─ agents/                  # list, new, [id]
│  │  ├─ skills/                  # list, [id]
│  │  └─ settings/page.tsx
│  ├─ components/
│  │  ├─ chat/                    # forked agent-chat-ui pieces with inline HITL
│  │  ├─ time-travel-rail.tsx
│  │  ├─ agent-form/
│  │  ├─ skill-form/              # SKILL.md editor (monaco)
│  │  └─ engagement/              # skeletons, optimistic UI, streaming
│  ├─ lib/
│  │  ├─ langgraph-client.ts
│  │  └─ control-plane.ts
│  └─ Dockerfile
├─ docker-compose.yml
├─ ARCHITECTURE.md
├─ CLAUDE.md
├─ DEFERRED.md
└─ README.md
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

# Full stack
docker compose up                # starts postgres, backend, frontend
docker compose down -v           # nuke volumes (resets DB)
```

---

## What NOT to do

- **Do not** implement anything in `DEFERRED.md` without explicit user request. The deferral is intentional, the rationale is documented, do not "be helpful" by sneaking it in.
- **Do not** swap `uv` for `pip`, or `pnpm` for `npm`/`yarn`, for convenience.
- **Do not** bypass the lock-config-per-thread rule. Threads snapshot agent config at first message, period.
- **Do not** store secrets in the DB in plaintext. Always encrypt via `harness.crypto` (Fernet, `HARNESS_ENCRYPTION_KEY`) — see ADR-0009. Never return a key/token in an API response.
- **Do not** reintroduce a `.env` file or `load_dotenv()`. Application config comes from the DB (`app_settings`, `models`); only boot-only values (`DATABASE_*`, `LANGSMITH_*`, `HARNESS_ENCRYPTION_KEY`, memory boot vars) come from the compose override — ADR-0010.
- **Do not** infer a model's provider from its name prefix. Resolve it through `harness.model_registry` (the `models` table) — ADR-0009.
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
