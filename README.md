# Manix — Personal Agent Harness

A self-hosted multi-agent platform: spin up domain-specific AI agents (movie
recommender, fitness coach, research assistant, …) by configuring a model,
system prompt, skills, MCP servers, and tools — all from a NextJS frontend.
A single supervisor agent fronts every conversation and routes to one or more
of your subagents based on the query.

**Status:** **v1.11 shipped** — router-plan-dispatch supervisor with
parallel/sequential stage fan-out, persisted subagent transcripts,
Activity Panel UI, batched Ask-User HITL that resumes end-to-end *including in
parallel stages* (siblings keep working while one asks), DB-first
configuration with encrypted secrets, and a standalone memory server.
Single-user (solo mode); multi-tenant schema in place so flipping it later
is additive.

> **Version numbers mark capability milestones only.** Tweaks and fixes ride
> along unnumbered — the `ARCHITECTURE.md` **Design changelog** is the
> authoritative, dated diff log and always describes the exact head state.
> This block is a summary of it, not a second source of truth.

For the full design + design changelog, read `ARCHITECTURE.md`. For
postponed scope, read `DEFERRED.md`. Don't implement anything in
`DEFERRED.md` without explicit intent.

### Current status / next phase

**Shipped (v1.0 → v1.10):**
- v1.0 — initial scaffold, supervisor + deepagent subagents, HITL,
  PostgresSaver, control plane, NextJS admin + chat
- v1.1 — router-plan supervisor: structured `PlanLLM` (sequential ×
  parallel stages), `Send`-based fan-out, direct `invoke_subagent`
  dispatch (no `transfer_to_*` tool indirection), isolated
  `checkpoint_ns = sub:<agent>:<call_id>` per subagent run
- v1.2 — persisted subagent transcripts in the activity log (transcript
  capped at 120 msgs / 4k chars per msg)
- v1.3 — Activity Panel UI: per-turn grouping (router_decided →
  final_emitted), ambient liveness during dead air, expandable subagent
  rows with tool-call visibility. The panel narrates the *how*; the answer
  lives in the bubble (ADR-0001)
- v1.5 — sharper orchestration (three PRs): inline Test panel
  (`POST /agents/test`) for unsaved-config one-shot runs; user-configurable
  sub-sub-agents (`agent_sub_subagents` table + `sub-agents` tab); typed
  inter-stage data channel (`stage_outputs` reducer + `depends_on_stages`
  on `TaskSpecLLM`, with server-side splicing of upstream outputs into
  downstream task bodies)
- v1.6 — Ask-User HITL: builtin `ask_user` tool on every subagent, chip-card
  UI in chat, Skip + Other support ([ADR-0007](docs/adr/0007-ask-user-hitl-via-builtin-tool.md))
- v1.7 — batched Ask-User: 1–3 chip-shaped questions in one card, one
  Submit, position-matched resume ([ADR-0008](docs/adr/0008-ask-user-batched-asks.md))
- v1.8 — DB-first configuration: the `models` table + Fernet-encrypted API
  keys are the source of truth, `app_settings` holds general config, `.env`
  is gone, skills move DB-only (`skills.body` + `skill_assets`)
  ([ADR-0009](docs/adr/0009-models-and-secrets-in-postgres.md),
  [ADR-0010](docs/adr/0010-zero-dotenv-db-first-setup.md),
  [ADR-0011](docs/adr/0011-skills-storage-db-only.md))
- v1.9 — frontend-driven model config (Settings → Models & keys; catalog
  hard-enforced) + memory extraction moved into the harness so it runs on
  the user's default catalog model, any provider
- v1.10 — HITL interrupt bridge: `ask_user` and tool-approval now pause the
  supervisor thread and resume the exact paused subagent end-to-end, for
  single-subagent stages ([ADR-0012](docs/adr/0012-hitl-resume-through-imperative-dispatch.md))
- v1.11 — parallel-stage HITL: a subagent can ask while its siblings keep
  working, and simultaneous questions queue and drain one at a time
  ([ADR-0013](docs/adr/0013-parallel-stage-hitl.md))
- Lock-config-per-thread snapshot + drift warning is live, and sub-resource
  edits (skills / MCPs / tools / sub-subagents) bump `agent_configs.version`
  too. The full historical replay table is still deferred — see `DEFERRED.md`

**Also live (not version-numbered):**
- **Memory server** (`apps/memory-server`) — standalone MCP service with its
  own database, episodic + semantic stores, and an extractor the harness
  drives per turn ([ADR-0001](docs/adr/0001-memory-as-standalone-mcp-server.md),
  [ADR-0002](docs/adr/0002-memory-writes-flow-through-the-harness.md))
- **PWA + mobile-responsive layout** on the frontend
- **OpenAI reasoning-model transport** (2026-08-27) — `gpt-5.x` / codex
  models route to the Responses API, and structured output is pinned to a
  non-streaming call

**Next phase (deferred — see `DEFERRED.md` for plans + triggers):**
- Parallel-stage HITL — interrupt-id-keyed resume + a frontend interrupt
  queue (single-subagent stages already work; parallel stages stop with a
  graceful note)
- Reasoning Stream — per-agent opt-in extended-thinking blocks
  surfaced in the Activity Panel (ADR-0001 sanctioned path)
- Semantic-search-then-delegate routing (`find_agent` + `transfer_to_agent`)
- `@agent-name` direct addressing as an escape hatch
- Strict lock-config-per-thread: `agent_config_versions` history table
  + historical replay (snapshot+warn already shipped)
- HITL via LangChain v1 `HumanInTheLoopMiddleware` (today: custom
  per-tool interrupt wrapper)
- Transport as a catalog column on `models`, replacing the OpenAI
  model-name prefix heuristic

**Deferred to v2 / future:** per-step subagent drill-down for time
travel, NextAuth + subscriptions, pluggable secret backend, encryption-key
rotation, cloud deploy.

### Coming back after time away?

1. Read the tail of `ARCHITECTURE.md`'s **Design changelog** — newest entry
   first. That's the authoritative head state.
2. Read `DEFERRED.md` for what's intentionally *not* built, and why.
3. Run `./scripts/setup.sh`, then `docker compose up`.

Then follow the tweak / refactor / rebuild workflow in `CLAUDE.md` before
changing anything architectural.

---

## Stack at a glance

| Layer | Choice |
|---|---|
| Orchestration | LangChain supervisor (`langchain.agents.create_agent`) over `deepagents` subagents |
| Provider abstraction | `init_chat_model` (Anthropic / OpenAI / Google / Ollama) |
| Persistence + time travel | `PostgresSaver` (one shared instance — non-negotiable for HITL) |
| MCP integration | `langchain-mcp-adapters` per agent |
| Backend runtime | LangGraph Server (production runtime image `langchain/langgraph-api`) + custom HTTP routes (Starlette via `langgraph.json#http`) |
| Frontend | NextJS 15 App Router + `@langchain/langgraph-sdk/react` (`useStream` with `fetchStateHistory: true` for branching) |
| DB | PostgreSQL 16 — checkpoints + control plane in one engine |
| Pub/sub | Redis 7 — required by the production runtime to stream output from background runs |
| Observability | LangSmith from day one + structlog JSON |
| Deploy | Docker Compose, local-only for v1 (containers are cloud-ready) |

---

## Layout

```
.
├─ ARCHITECTURE.md       # full design, diagrams, rationale, design changelog
├─ CONTEXT.md            # domain glossary (canonical terms)
├─ CLAUDE.md             # project memory for Claude Code
├─ DEFERRED.md           # postponed scope (DO NOT silently implement)
├─ docs/adr/             # architecture decision records
├─ docker-compose.yml
├─ docker-compose.override.yml  # generated by setup.sh (gitignored) — boot secrets
├─ apps/memory-server/   # standalone memory MCP service (own DB + migrations)
├─ backend/              # Python via uv
│  ├─ pyproject.toml
│  ├─ langgraph.json     # graph + http app registration
│  ├─ migrations/*.sql   # 001_init … 006_model_deployment
│  ├─ src/harness/
│  │  ├─ supervisor.py             # build_supervisor(user_id) — 6-node graph
│  │  ├─ router_prompt.py          # PlanLLM-shaped routing prompt
│  │  ├─ subagent_factory.py       # build_subagent(id) → deepagent
│  │  ├─ subagent_dispatch.py      # invoke_subagent() + HITL interrupt bridge
│  │  ├─ skill_loader.py           # DB skill reader + pure load-mode dispatch
│  │  ├─ crypto.py                 # Fernet encrypt/decrypt for secrets
│  │  ├─ model_registry.py         # models table → provider + decrypted key
│  │  ├─ memory_client.py          # memory-server MCP client
│  │  ├─ memory_extract.py         # per-turn fact extraction (default model)
│  │  ├─ app_config.py             # app_settings loader (no .env)
│  │  ├─ setup_cli.py              # `python -m harness.setup_cli apply`
│  │  ├─ checkpoint.py             # shared AsyncPostgresSaver
│  │  ├─ control_plane/            # /agents /skills /models /mcps /threads /settings
│  │  └─ tools/                    # builtin catalog + ask_user + sub-sub-agents
│  └─ tests/
└─ frontend/             # NextJS via pnpm
   ├─ app/{chat,agents,skills,settings}/...
   ├─ components/{chat,admin,agent-form,skill-form,ui}/...
   └─ lib/{env,langgraph-client,control-plane}.ts
```

---

## Quick start (Docker — recommended)

To run `setup.sh` you only need a free-tier LangSmith key. Model provider keys
are added later, in the app.

| What | Required? | Where | Notes |
|---|---|---|---|
| `LANGSMITH_API_KEY` | **Yes (at setup)** | https://smith.langchain.com | Free tier is fine. The LangGraph production runtime image **refuses to boot without it** — it's the one secret setup.sh must collect. |
| A model provider key (Anthropic / OpenAI / Google / Ollama) | **Yes (in the app)** | https://console.anthropic.com/settings/keys · https://platform.openai.com/api-keys · https://ollama.com/download | Added after first boot in **Settings → Models & keys** (Test, then Save). Ollama can be local or cloud. |
| `OPENAI_API_KEY` (memory embeddings) | Optional (at setup) | https://platform.openai.com/api-keys | Only powers the **memory** feature. Without it, memory silently no-ops — everything else works. |

Then, one command:

```bash
git clone <this repo> manix && cd manix
./scripts/setup.sh
```

`setup.sh` is **DB-first** and needs no `.env`. It checks Docker, generates the
boot secrets (`HARNESS_ENCRYPTION_KEY` + a memory bearer token) into a
gitignored `docker-compose.override.yml`, provisions the database (starts
Postgres, ensures the `memory` DB, **runs migrations to create every table**),
prompts once for the **LangSmith key** (verified with a live ping) and an
optional memory-embeddings key, then runs `docker compose up --build --wait`. It
does **not** ask about model providers — the catalog starts empty.

After it's up, open **http://localhost:3000 → Settings → Models & keys**, pick a
provider, enter a model id + API key, click **Test** (a live ping through the
backend), then **Save** — it lands encrypted in the `models` table. Set one as
the default, and you can create agents and chat. Ollama models are added as
**local** (your machine's Ollama) or **cloud** (a remote endpoint + optional
key), with a "List models" button that reads the endpoint's installed models.
Re-running `setup.sh` is safe — the encryption key is reused.

<details>
<summary>Native dev (langgraph dev, no compose)</summary>

There is no `.env`. Export the boot-only values in your shell, then use the app
to add a provider key + model (Settings → Models & keys), or run the setup CLI:

```bash
export HARNESS_ENCRYPTION_KEY="$(python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
export DATABASE_URL="postgresql://harness:harness@localhost:5432/harness"
export LANGSMITH_API_KEY="ls-..."          # required by the runtime
uv run python -m harness.migrate           # create + migrate the DB
uv run langgraph dev
```
</details>

The compose stack runs the **LangGraph production runtime image**
(`langchain/langgraph-api:3.12`), not `langgraph dev`. That's what gives you
real Postgres-backed threads/runs/checkpoints, Redis-backed run streaming,
and the canonical SDK branching primitives. First boot takes a few minutes
to pull the base image and install deps.

Services (five containers — `docker compose up` starts all of them):
- **Frontend:** http://localhost:3000
- **Backend (LangGraph Server + control plane):** http://localhost:2024
  (host port 2024 → container port 8000, so `NEXT_PUBLIC_API_URL` stays
  unchanged)
- **Memory server** (`apps/memory-server`, ADR-0001): standalone MCP server on
  `localhost:8765`, owns the `memory` database. The supervisor reads your
  stored facts from it on the chat path. Boots fine without `OPENAI_API_KEY`,
  but recall/write silently no-op until the key is set.
- **Postgres:** `localhost:5432` user/pass/db = `harness` (also hosts the
  `memory` DB, auto-created on first boot)
- **Redis:** internal only (no host port exposed)

First-run flow:
1. Open http://localhost:3000 — redirects to `/chat`. A **`general-assistant`
   agent is seeded on first boot** using the provider you chose in setup, so
   you can start chatting immediately. (Disable with
   `HARNESS_AUTOSEED_AGENT=false`; delete or edit it like any agent.)
2. To add specialised agents: `/agents` → **+ New agent**. The form defaults
   to your chosen provider/model; give it a name (e.g. `movie-recommender`),
   a system prompt, save.
3. Open the saved agent and attach skills / MCP servers / builtin tools.
4. Back to `/chat` → talk. The supervisor routes to the best-fitting agent.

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

There is **no `.env`** — application config lives in Postgres (ADR-0009,
ADR-0010). `setup.sh` writes it; **Settings → Models & keys** in the app edits
it at runtime with no restart.

### Provider keys + models

Provider API keys and the model catalog live in the `models` table, encrypted
at rest (Fernet, keyed by `HARNESS_ENCRYPTION_KEY`). Add/edit/remove them from
**Settings → Models & keys** (a modal): pick a provider, enter a model id + key,
click **Test** (the backend live-pings the entered values — nothing is saved
until it passes), then **Save**. Enable/disable and set a default per model. Keys
are write-only — the UI and API never show them back (only "key present"). Ollama
models choose a **local** (host daemon) or **cloud** (remote `base_url` +
optional key) deployment, with a "List models" button that reads the endpoint's
installed models. The catalog is the enforced source of truth: an agent (and the
supervisor model) can only use a model that's present + enabled here.

### Boot-only env (compose override)

The few values that can't come from the DB are injected by the
setup.sh-generated, gitignored `docker-compose.override.yml`:
`HARNESS_ENCRYPTION_KEY`, `LANGSMITH_API_KEY` / `LANGSMITH_TRACING` /
`LANGSMITH_PROJECT`, and the memory-server bearer token + embeddings key.
`DATABASE_*` and `REDIS_URI` come from the base compose file.

### Ollama

The ollama base URL is stored in `app_settings` (default
`http://host.docker.internal:11434`, which works on Mac/Windows). On Linux the
compose file adds `extra_hosts: host.docker.internal:host-gateway` — make sure
your firewall lets the bridge through.

### MCP secrets

MCP auth tokens are stored **encrypted** in `agent_mcp_servers.auth_token_encrypted`
(ADR-0009). Enter the token in the agent's MCP form (write-only password field);
it's encrypted on save and never shown again — the form displays only "token set".

### Supervisor model + routing prompt

The routing supervisor's model is `user_supervisor_settings.supervisor_model`
(set from **Settings** or by `setup.sh`). Its provider + API key are resolved
from the `models` table via `harness.model_registry` — a DB lookup, not a
name-prefix guess. Only models in the catalog are selectable; if the supervisor
model isn't configured, the supervisor fails with "run scripts/setup.sh".
Ollama-backed supervisors automatically use the stored ollama base URL. Routing
quality depends on the supervisor model — small local models may plan stages
less reliably than Haiku-class models.

---

## How the moving parts fit

```
browser ──useStream──▶ LangGraph Server ──▶ Postgres (threads + checkpoints)
                       │                 ──▶ Redis    (run-stream pub/sub)
                       │                 ──▶ memory-server (MCP, :8765) ──▶ Postgres (memory DB)
                       │
                       ├── supervisor graph (6 nodes)
                       │     router_node ─ chitchat_node ─(reads user facts from memory-server)
                       │                 └ stage_runner ─Send─▶ run_subagent (×N parallel)
                       │                                          │
                       │                                          └ collect_stage ─▶ next stage
                       │                                                            └ emit_final
                       │     router emits PlanLLM { stages: list[list[TaskSpec]] }
                       │     each run_subagent runs under checkpoint_ns=sub:<name>:<call_id>
                       │
                       ├── subagents (create_deep_agent, one per agent_config)
                       │     └─ tools = builtins + MCP + always/discoverable skills
                       │     └─ sub-sub-agents = fixed: research-agent, summarizer
                       │     └─ HITL: custom interrupt() wrapper per tool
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

# Inspect config (all in the DB now)
docker compose exec postgres psql -U harness -d harness -c \
  "SELECT provider, model, enabled, is_default, api_key_encrypted IS NOT NULL AS has_key FROM models"
docker compose exec postgres psql -U harness -d harness -c "SELECT id, name FROM skills"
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

Locked decisions (supervisor model, shared `PostgresSaver`, encrypted-in-DB
secrets per ADR-0009, no separate FastAPI, etc.) live in `CLAUDE.md` and
`ARCHITECTURE.md`. Don't silently change them.

---

## Troubleshooting

**Backend exits at boot.** Check `docker compose logs backend`. The two
common causes are:
- **Missing `LANGSMITH_API_KEY`** — the production runtime image refuses to
  start without one. It lives in the setup.sh-generated
  `docker-compose.override.yml`; if that file is missing, run
  `./scripts/setup.sh` (free tier is fine).
- **Missing `HARNESS_ENCRYPTION_KEY`** — the app can't decrypt provider keys.
  Same fix: it's in the compose override; run `./scripts/setup.sh`.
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
