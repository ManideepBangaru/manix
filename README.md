# Manix — Personal Agent Harness

A self-hosted multi-agent platform: spin up domain-specific AI agents (movie
recommender, fitness coach, research assistant, …) by configuring a model,
system prompt, skills, MCP servers, and tools — all from a NextJS frontend.
A single supervisor agent fronts every conversation and routes to one or more
of your subagents based on the query.

**Status:** v1.0 design locked, scaffolded end-to-end. Single-user (solo
mode); multi-tenant schema in place so flipping it later is additive.

For the full design, read `ARCHITECTURE.md`. For postponed scope, read
`DEFERRED.md`. Don't implement anything in `DEFERRED.md` without explicit
intent.

---

## Stack at a glance

| Layer | Choice |
|---|---|
| Orchestration | LangGraph supervisor (`create_react_agent`) over `deepagents` subagents |
| Provider abstraction | `init_chat_model` (Anthropic / OpenAI / Google / Ollama) |
| Persistence + time travel | `PostgresSaver` (one shared instance — non-negotiable for HITL) |
| MCP integration | `langchain-mcp-adapters` per agent |
| Backend runtime | LangGraph Server + custom HTTP routes (Starlette via `langgraph.json#http`) |
| Frontend | NextJS 15 App Router + `@langchain/langgraph-sdk/react` (`useStream`) |
| DB | PostgreSQL 16 — checkpoints + control plane in one engine |
| Observability | LangSmith from day one + structlog JSON |
| Deploy | Docker Compose, local-only for v1 (containers are cloud-ready) |

---

## Layout

```
.
├─ ARCHITECTURE.md       # full design, diagrams, rationale
├─ CLAUDE.md             # project memory for Claude Code
├─ DEFERRED.md           # postponed scope (DO NOT silently implement)
├─ docker-compose.yml
├─ .env.example          # backend env template
├─ backend/              # Python via uv
│  ├─ pyproject.toml
│  ├─ langgraph.json     # graph + http app registration
│  ├─ migrations/001_init.sql
│  ├─ src/harness/
│  │  ├─ supervisor.py             # build_supervisor(user_id)
│  │  ├─ subagent_factory.py       # build_subagent(id) → deepagent
│  │  ├─ subagent_as_tool.py       # transfer_to_<name>(task) wrapper
│  │  ├─ skill_loader.py           # SKILL.md folder I/O + load-mode dispatch
│  │  ├─ checkpoint.py             # shared AsyncPostgresSaver
│  │  ├─ control_plane/            # /agents /skills /mcps /threads /settings
│  │  └─ tools/                    # builtin catalog + fixed sub-sub-agents
│  ├─ data/skills/me/              # solo user's SKILL.md folders
│  └─ tests/
└─ frontend/             # NextJS via pnpm
   ├─ app/{chat,agents,skills,settings}/...
   ├─ components/{chat,admin,agent-form,skill-form,ui}/...
   └─ lib/{env,langgraph-client,control-plane}.ts
```

---

## Quick start (Docker — recommended)

You need: Docker, an Anthropic API key (default supervisor is Claude Haiku 4.5).

```bash
git clone <this repo> manix && cd manix
cp .env.example .env
# Edit .env — at minimum set ANTHROPIC_API_KEY.
# Optional: OPENAI_API_KEY, GOOGLE_API_KEY, LANGSMITH_API_KEY.

docker compose up --build
```

Once everything is healthy:
- **Frontend:** http://localhost:3000
- **Backend (LangGraph Server + control plane):** http://localhost:2024
- **Postgres:** `localhost:5432` user/pass/db = `harness`

First-run flow:
1. Open http://localhost:3000 — redirects to `/chat`. The thread list will
   be empty.
2. Go to `/agents` → **+ New agent**. Pick a provider whose key you set,
   give it a name (e.g. `movie-recommender`), a system prompt, save.
3. Open the saved agent and attach skills / MCP servers / builtin tools.
4. Back to `/chat` → talk. The supervisor will pick your agent.

---

## Local dev (without Docker)

You need: Postgres 16 reachable, `uv`, `pnpm`, Node 20+, Python 3.12.

```bash
# Backend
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
browser ──useStream──▶ LangGraph Server ──▶ Postgres (checkpoints)
                       │
                       ├── supervisor (create_react_agent, plain router)
                       │     └─ tools = transfer_to_<name>(task) per subagent
                       │
                       ├── subagents (create_deep_agent, one per agent_config)
                       │     └─ tools = builtins + MCP + discoverable skills
                       │     └─ subagents = fixed: research-agent, summarizer
                       │
                       └── /agents /skills /mcps /threads /settings (Starlette)
```

- **Lock-config-per-thread**: editing an agent bumps `agent_configs.version`
  and busts the subagent cache. In-flight threads keep the version they
  snapshotted at first message — so time travel honestly replays the past.
- **HITL**: setting `require_tool_approval=true` on an agent wraps every
  tool with an `interrupt({type:"tool_approval", …})` gate. The frontend
  reads `stream.interrupt.value` and renders an inline approve / reject /
  edit-args card. Resume goes back as `Command(resume=…)`.
- **Time travel**: the right rail in `/chat/[threadId]` lists checkpoints
  via `aget_state_history`; "Fork here" creates a new thread at the picked
  checkpoint. v1 is supervisor-message granularity only — per-step subagent
  drilldown is `DEFERRED.md` v2.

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

**Backend exits at boot.** Check `docker compose logs backend`. The lifespan
handler runs migrations + `PostgresSaver.setup()` first; a missing
`DATABASE_URL` or unreachable Postgres surfaces here.

**`/agents` returns []** but you created one. Verify the `X-Harness-User`
header matches `HARNESS_OWNER_ID` (default `me`). The frontend sends it
automatically; if you're poking with `curl`, set it.

**Supervisor refuses to call my agent.** Check `subagent_enabled = TRUE` and
the agent's `description` is informative — the supervisor routes off the
description in the `transfer_to_<name>` tool. Improve the description, or
override the routing prompt in `/settings`.

**HITL card never appears.** `require_tool_approval` must be true on the
agent (not the supervisor). Toggle it from the agent edit page.

**Ollama unreachable from container (Linux).** `extra_hosts` in
`docker-compose.yml` should fix it. If your distro's Docker is older, fall
back to `network_mode: host` on the backend service.

---

## License

TBD (personal project).
