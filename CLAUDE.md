# Project: Manix — Personal Agent Harness

A self-hosted multi-agent platform built on LangGraph + deepagents. Single user
(solo mode) for v1, designed so that flipping it to a multi-tenant subscription
model later is additive, not a rebuild.

**Status:** **v1.12 shipped.** This is a working system, not a design document —
running under Docker Compose.

**Sources of truth, in priority order:**
1. `ARCHITECTURE.md` — the full design *and* the **Design changelog** at the
   bottom, which is the authoritative dated diff log. When this file and the
   changelog disagree, the changelog wins.
2. `docs/adr/` — the decisions with rationale. ADR-0009 through ADR-0014 are
   the ones most likely to bite you. **Read the amendment blockquote at the top
   of an ADR before the body** — several of them reverse a Consequence.
3. `CONTEXT.md` — the domain glossary. Use its canonical terms.
4. `DEFERRED.md` — postponed scope. **Read it before building anything** —
   many things are intentionally deferred, with the reasoning recorded.

> **Versioning rule:** version numbers mark *capability* milestones only.
> Tweaks and fixes ride along unnumbered. Never infer the head state from a
> version number — read the changelog.

---

## Owner preferences (must follow)

- **Languages:** Python > Rust > Go for backend; TypeScript / NextJS for frontend
- **Python deps:** always `uv`, never bare `pip`
- **LLM stack:** LangChain ecosystem (`langchain`, `langgraph`, `langsmith`, `deepagents`) is the default for any LLM work — choosing something else requires explicit justification
- **Frontend:** NextJS App Router
- **Workflow:** system design before code. Produce **What / Why / How** structured docs with the right balance of detail. Mermaid diagrams over prose for non-trivial systems.
- **Deliverables:** full files only, no partial diffs or "fill in this section" stubs. If a file is generated, it must be complete and runnable.
- **Git:** local-first. After commit + merge, stop. Do not push to origin unless explicitly told to.

---

## Stack

**Backend (Python 3.12+, managed with `uv`):**
- `langgraph` + `deepagents` for orchestration
- `langchain-mcp-adapters` (`MultiServerMCPClient`) for per-agent MCP tools
- `harness.model_registry` for provider access — a **DB lookup** against the
  `models` table, never `init_chat_model` on a bare name and never a
  name-prefix heuristic
- `langgraph.checkpoint.postgres.AsyncPostgresSaver` for checkpointing — gives
  time travel and persistence for free
- LangGraph Server (production runtime image `langchain/langgraph-api:3.12`) as
  the runtime — *not* `langgraph dev`, which is in-memory by design and ignores
  the `PostgresSaver`
- Control plane mounted via `langgraph.json`'s `http` field
  (`control_plane/app.py:app`) — no separate FastAPI service
- `langsmith` tracing wired from day one; `structlog` for JSON logs

**Frontend (Node 20+, managed with `pnpm`):**
- NextJS App Router, PWA-enabled, mobile-responsive
- `@langchain/langgraph-sdk/react` (`useStream`, `useThreads`)

**Data:**
- PostgreSQL 16 — `harness` DB holds checkpoints + control-plane tables;
  a separate `memory` DB on the same instance is owned by the memory server
- Redis 7 — run streaming for the production runtime (internal only)

**Deploy:** Docker Compose, local-only for v1, five containers. Ollama reachable
via `host.docker.internal:11434`. Containers are cloud-ready.

---

## How it actually works

### Two graphs

`langgraph.json` registers **two**: `supervisor` (auto-route, below) and `agent`
(direct-to-one-agent, `harness/direct.py`, ADR-0014). A thread is bound to one
of them at its first message and the composer's route chip picks which. They
share `_run_guarded`, so the deadline, fault isolation and HITL bridge cannot
drift apart.

### Supervisor — a 6-node router-plan-dispatch graph

Not a tool-calling agent. `supervisor.py` builds an explicit `StateGraph`:

```
START → router → chitchat → END
              ↘ stage_runner → run_subagent (×N via Send) → collect_stage ─┐
                     ↑______________________________________________________│
                                                              → emit_final → END
```

- **`router`** produces a structured `PlanLLM { stages: list[list[TaskSpec]] }`
  — outer list is sequential, inner list is parallel. It can also route to
  `chitchat` for anything that needs no specialist.
- **`stage_runner`** fans out one stage via LangGraph `Send` edges, splicing
  upstream stage outputs into downstream task bodies (`depends_on_stages` on
  `TaskSpecLLM`, `stage_outputs` reducer on state).
- **`run_subagent`** calls `subagent_dispatch.invoke_subagent` directly. There
  is **no `transfer_to_<name>` tool indirection** — that was the v1.0 design and
  was replaced in v1.1. Each run is isolated under
  `checkpoint_ns = sub:<name>:<call_id>`.
- **`emit_final`** is the only path by which answer text reaches the user.

### Subagents

Each user-created agent is a `create_deep_agent(...)` instance built by
`subagent_factory.build_subagent` — planning (`write_todos`), virtual filesystem,
and sub-sub-agent delegation come for free. Per agent: model, system prompt,
skills, MCP servers, builtin tools, sub-sub-agents, `require_tool_approval`,
`ask_user_enabled`.

**Sub-sub-agents** are user-configurable (`agent_sub_subagents` table, shipped
v1.5). `tools/defaults.py` supplies `general-purpose`, `research-agent` and
`summarizer` as a baseline; `_merge_sub_subagents` layers the user's on top.

**A sub-sub-agent gets exactly the builtin tools its own spec names** — no MCP
tools, no skills, no `ask_user` — because deepagents falls back to the parent's
list only when the `tools` key is *absent*, and every spec sets it. The one
exception is `general-purpose`, whose spec deliberately omits the key so it
inherits everything; `_with_ask_user_guidance` is what gives it the ask_user
strategy block to go with the tool. See `CONTEXT.md` → "Sub-agent tools".

### Activity Panel

`activity_log` channel on `SupervisorState` carries `router_decided`,
`stage_started`, `subagent_started/finished` (transcript capped 120 msgs / 4 KB
each), `final_emitted`, `chitchat_replied`. Frontend renders it in
`ActivityPanel.tsx` + `activityReducer.ts` + `useActivityStream.ts`.

**The panel narrates the *how*, never the *what*.** Subagent answer tokens never
appear in it — subagent chat models are tagged `nostream` so LangGraph's
`messages` stream mode omits them. Re-introducing answer text requires an ADR.
See `CONTEXT.md` and ADR-0001 (subagent panel).

### HITL

Two interrupt types, one mechanism:
- **`tool_approval`** — per-tool wrapper in `subagent_factory.py` calls
  `interrupt({type: "tool_approval", …})` when `require_tool_approval` is set.
- **`ask_user`** — builtin tool (`tools/ask_user.py`), 1–3 chip-shaped questions
  per batch, `ASK_USER_BATCH_CAP = 1` batch per dispatch. A dispatch is **one
  plan task**, so a three-specialist turn has three independent budgets — say
  "per task", never "per turn".

**When to ask is a contract between two prompts.** The router ends an
under-specified task with `MISSING: <axis>, <axis>` (rule 5,
`router_prompt.py`) and the strategy block in `ask_user.py` reads that marker as
the ask/don't-ask switch. Change the phrasing on one side and the other breaks
silently. An absent marker means nobody checked — direct-mode turns have no
router — not that the request is complete.

Both bubble up through the **interrupt bridge** in `subagent_dispatch.py`
(ADR-0012): the dispatch node reads the subagent's persisted state to tell
fresh-vs-resume, re-raises the pending `Interrupt` at supervisor level, then
resume-drives the subagent with `Command(resume=…)` under its own namespace.

**Parallel stages included** (ADR-0013, v1.11). A subagent in a parallel stage
pauses and asks normally; siblings keep running to completion in the same
superstep. Several simultaneous asks queue and drain one card at a time, keyed
by LangGraph's `Interrupt.id` — the runtime's own pending list is the queue, so
don't add one. Every interrupt payload is stamped with the dispatching agent's
`call_id`/`agent`/`agent_id` (overwritten, not defaulted).

### Skills

Anthropic-style markdown packs: `SKILL.md` (YAML frontmatter `name` +
`description` + `version`, then a markdown body) plus optional text assets.
**DB-only** (ADR-0011) — body in `skills.body`, assets in `skill_assets`. No
filesystem, no `folder_path`, no volume mount. The pre-005 folder backfill is
`migrations/007_skill_body_backfill.sql`; `harness.skill_import` and the
`backend/data/skills` mount it read are gone.

Two load modes per agent assignment (`agent_skills.load_mode`):
- `always` — body appended to deepagent instructions; assets preloaded into the
  virtual filesystem
- `discoverable` — registered as a `load_skill_<name>` tool; fetched into
  context only on invocation

### Configuration & secrets

**DB-first, zero-dotenv** (ADR-0009, ADR-0010). The `models` table is the
catalog and is **hard-enforced** (`model_registry.is_enabled`) — agent
create/edit, the test panel, and the supervisor model all reject a model that
isn't present and enabled. Managed entirely from **Settings → Models & keys**.
First boot has an empty catalog; add a model before agents work.

Provider API keys and MCP auth tokens are Fernet-encrypted (`harness.crypto`,
keyed by `HARNESS_ENCRYPTION_KEY`) and never returned by the API — responses
carry `has_auth_token` / `has_api_key` booleans.

Only boot-only values live outside the DB (`DATABASE_*`, `LANGSMITH_*`,
`HARNESS_ENCRYPTION_KEY`, memory boot vars), in a `setup.sh`-generated,
gitignored `docker-compose.override.yml`.

### Memory

`apps/memory-server` is a **standalone MCP service** (ADR-0001) with its own
database, episodic + semantic stores, and embeddings. Writes flow through the
harness, not direct from the model (ADR-0002). Extraction runs **in the
harness** (`memory_extract.py` via `model_registry`) on the user's default
catalog model — any provider — between the server's `prepare_extraction` and
`apply_extraction` calls, so no provider key crosses the MCP wire. Embeddings
still require OpenAI.

### Time travel & config locking

Fork at **supervisor message-boundary granularity only**. Per-step subagent
drill-down is v2.

Threads snapshot `agent_config_version` at first dispatch and warn on drift.
`agent_configs.version` bumps on PATCH *and* on sub-resource attach/detach
(`_bump_agent_version_if_exists`). Full historical replay via an
`agent_config_versions` table is still deferred.

### Multi-tenancy

**v1 = solo mode.** No login UI, `user_id = 'me'`. But the schema is
multi-tenant from day one: every business table carries `owner_id`,
`agent_configs` has a `visibility` enum, and an empty `subscriptions` table
exists. Flipping to multi-user is additive.

---

## Layout

```
.
├─ ARCHITECTURE.md        # design + authoritative Design changelog
├─ CONTEXT.md             # domain glossary
├─ CLAUDE.md              # this file (AGENTS.md symlinks here)
├─ DEFERRED.md            # postponed scope — READ BEFORE BUILDING
├─ docs/adr/              # decision records
├─ docs/agents/           # issue tracker, triage labels, domain conventions
├─ docker-compose.yml
├─ docker-compose.override.yml   # generated by setup.sh, gitignored
├─ scripts/setup.sh
├─ apps/memory-server/    # standalone memory MCP service, own DB + migrations
├─ backend/               # Python via uv
│  ├─ langgraph.json      # supervisor + agent graphs, control-plane http app
│  ├─ migrations/         # 001_init … 007_skill_body_backfill
│  ├─ src/harness/
│  │  ├─ supervisor.py            # the 6-node graph
│  │  ├─ direct.py                # direct-to-agent graph (ADR-0014)
│  │  ├─ router_prompt.py         # PlanLLM routing prompt
│  │  ├─ subagent_factory.py      # build_subagent → create_deep_agent
│  │  ├─ subagent_dispatch.py     # invoke_subagent + HITL interrupt bridge
│  │  ├─ model_registry.py        # models table → provider, key, transport
│  │  ├─ crypto.py                # Fernet
│  │  ├─ skill_loader.py          # DB skill reader + load-mode dispatch
│  │  ├─ memory_client.py         # memory-server MCP client
│  │  ├─ memory_extract.py        # per-turn extraction on the default model
│  │  ├─ app_config.py            # app_settings loader (no .env)
│  │  ├─ bootstrap.py             # lifespan: migrations, saver setup, wiring
│  │  ├─ control_plane/           # /agents /skills /models /mcps /threads /settings
│  │  └─ tools/                   # builtin catalog, ask_user, sub-subagent defaults
│  └─ tests/
└─ frontend/              # NextJS via pnpm
   ├─ app/{chat,agents,skills,settings}/
   ├─ components/chat/    # ActivityPanel, activityReducer, AskUserCard, HitlApprovalCard
   ├─ components/{admin,agent-form,skill-form,settings,ui}/
   └─ lib/{env,langgraph-client,control-plane}.ts
```

---

## Coding conventions

- **Python:** type hints on every function. Pydantic for external schemas, TypedDict for LangGraph state. Async by default for I/O. Structured logging via `structlog`. `ruff` for lint, `pyright` strict for type-check.
- **TypeScript:** strict mode. `zod` for runtime validation. React Server Components where reasonable. `eslint` + `prettier`.
- **Tests:** at least one happy-path test per node / route. `pytest` + `pytest-asyncio` backend, `vitest` frontend.
- **Migrations:** raw SQL files numbered `NNN_description.sql`. Applied by the migration runner on backend container start.
- **Commits:** conventional commits (`feat:`, `fix:`, `chore:`, `docs:`). No exceptions — a fix that lands as "fixed couple of bugs" is unfindable later.

---

## Common commands

```bash
# First-time setup (Docker, DB-first — asks for LangSmith key only)
./scripts/setup.sh

# Full stack
docker compose up --build        # postgres, redis, backend, frontend, memory-server
docker compose down -v           # nuke volumes (resets DB)

# Backend
cd backend
uv sync
uv run pytest
uv run ruff check .
uv run pyright
uv run langgraph dev             # fast graph iteration ONLY — in-memory, ignores PostgresSaver

# Frontend
cd frontend
pnpm install
pnpm dev                         # :3000
pnpm test                        # vitest
pnpm typecheck
```

---

## What NOT to do

- **Do not** implement anything in `DEFERRED.md` without explicit user request. The deferral is intentional, the rationale is documented, do not "be helpful" by sneaking it in.
- **Do not** swap `uv` for `pip`, or `pnpm` for `npm`/`yarn`, for convenience.
- **Do not** bypass the lock-config-per-thread rule. Threads snapshot agent config at first message, period.
- **Do not** store secrets in the DB in plaintext. Always encrypt via `harness.crypto` (Fernet, `HARNESS_ENCRYPTION_KEY`) — ADR-0009. Never return a key/token in an API response.
- **Do not** reintroduce a `.env` file or `load_dotenv()`. Application config comes from the DB (`app_settings`, `models`); only boot-only values come from the compose override — ADR-0010.
- **Do not** infer a model's provider from its name prefix. Resolve it through `harness.model_registry` (the `models` table) — ADR-0009. (The OpenAI *transport* prefix list is a known, documented exception and is on the list to become a catalog column.)
- **Do not** let subagent answer text into the Activity Panel. The panel narrates the *how* — ADR-0001.
- **Do not** skip LangSmith tracing — it's wired from day one, not bolted on.
- **Do not** use `MemorySaver` anywhere, even in dev. Always `PostgresSaver` against a Postgres container.
- **Do not** add a separate FastAPI service for the control plane. It's mounted as custom HTTP routes inside LangGraph Server.
- **Do not** rewrite or re-question locked decisions without the user explicitly asking.
- **Do not** push to origin unless explicitly told to.

---

## Architectural workflow expectations

The owner uses skill-based design discipline (e.g. `/langchain-architect`,
`/production-architect`, `/ui-craft`, `/grill-with-docs`). When asked
architectural questions:

- Restate intent before designing
- Use **What / Why / How** structure
- Diagram with Mermaid
- Get sign-off before implementation
- Classify every change as **tweak / refactor / rebuild**:
  - **Tweak** (≤2 components, no schema change) — apply, then append a one-line entry to the Design changelog
  - **Refactor** (3–5 components, additive schema change) — pause, plan with What/Why/How + Mermaid, get sign-off, update the affected `ARCHITECTURE.md` sections and the changelog
  - **Rebuild** (architectural style flip or non-additive schema change) — say "this is a rebuild" explicitly, restart from design, archive the old version
- **Always append to the `ARCHITECTURE.md` Design changelog when done.** It is
  the only place the head state is recorded correctly.
- When implementing a deferred item, update `DEFERRED.md` too (strike it
  through and mark "shipped vX.Y", don't silently delete it).
- When reordering locked plans, produce ADR + plan + `DEFERRED.md` update in one
  pass, before writing new code.

---

## Agent skills

### Issue tracker

GitHub Issues on `ManideepBangaru/manix` via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default canonical vocabulary (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context layout — `CONTEXT.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
