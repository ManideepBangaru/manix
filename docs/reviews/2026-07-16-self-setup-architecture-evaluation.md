# Manix Architecture Evaluation — Self-Setup Readiness

**Mode:** EVALUATE (CTA skill) · **Date:** 2026-07-16 · **Scope:** current `main` + `feat-onboarding-experience` work-in-progress
**Question asked:** *"Evaluate the current architecture and suggest improvements so this can become a self-setup application."*

---

## 0. Executive Summary

- **Verdict:** The runtime architecture is healthy and appropriately sized (weighted rubric ≈ **3.3/5**). The gap to "self-setup" is not in the graph topology — it's in **distribution and first-run experience**: images build from source on the user's machine, the frontend bakes its API URL at build time, the app boots into an empty state, and secrets default to `dev-token-change-me`.
- **Biggest lever:** publish prebuilt images + make frontend config runtime-injectable. This turns "clone, wait ~10 min for builds, hope nothing conflicts" into "one command, ~2 min pull, running."
- **Biggest structural friction you cannot remove:** the LangGraph production runtime image refuses to boot without a `LANGSMITH_API_KEY`. A self-setup user must create a third-party account before first launch. Mitigate (validate keys *before* the 10-minute boot; link + explain), don't fight it.
- **Cost to a self-setup user:** ~$0 infra (local Docker) + LLM usage — Haiku 4.5 supervisor at $1/$5 per million input/output tokens; LangSmith free tier (5K traces/month) is adequate for solo use; memory embeddings are ~pennies/year.
- **First action:** ship the setup-script hardening (key validation pre-boot, generated secrets, port preflight) — it's <1 day and removes the three most common first-boot failures.

---

## 1. Context & Assumptions (What)

**What "self-setup" is taken to mean here** (stated because the term is ambiguous):

> A person who is *not* the author — with Docker installed and willing to obtain 1–2 API keys — can go from `git clone` to a working chat with a useful agent in **under 10 minutes**, without reading `ARCHITECTURE.md`, and without the author debugging their machine over chat.

That decomposes into three funnels, all evaluated below:
1. **Install funnel** — clone → keys → containers healthy.
2. **First-run funnel** — containers healthy → first successful agent conversation.
3. **Keep-running funnel** — survives reboots, key changes, and upgrades without a wipe.

**Assumptions:**
- Target audience for v-next: technical friends / early adopters (single-digit to low-double-digit installations), not a hosted SaaS. Cloud deploy remains deferred per `DEFERRED.md`.
- Solo mode (`user_id = 'me'`) stays; NextAuth stays deferred.
- Locked decisions in `CLAUDE.md` (LangGraph production runtime, shared `PostgresSaver`, env-var-only secrets, no separate FastAPI) are respected — nothing below requires re-opening them.

**Evidence base:** `docker-compose.yml`, `scripts/setup.sh` (untracked, this branch), `README.md`, `backend/src/harness/{config,bootstrap,migrate}.py`, `backend/langgraph.json`, `frontend/lib/env.ts`, `frontend/Dockerfile` args, `DEFERRED.md`, `ops/postgres/postgres-init.sh`.

---

## 2. Requirements (What)

**Functional (self-setup):**
- One-command install (`./scripts/setup.sh`) — *exists, this branch*.
- Collect and validate required keys before any long-running step.
- First-boot self-bootstrap: DB creation, migrations, seed data — *exists for the memory DB and migrations; missing for agents*.
- A first-run path in the UI that gets the user to a working conversation.

**Non-functional (numeric targets):**

| Target | Value | Current estimate |
|---|---|---|
| Clone → healthy stack | ≤ 5 min | ~8–15 min (source builds: `uv sync` + `next build` + image pulls) |
| Healthy stack → first useful chat | ≤ 3 min | 5–10 min (manual agent creation, prompt authoring) |
| Setup success rate on a clean macOS/Linux box | ≥ 90% | unmeasured; known failure classes: port 5432 conflict, invalid/blank keys discovered only at boot, Linux `host.docker.internal` |
| Data survives host reboot | yes | partial — named volume survives, but no `restart:` policy, so containers stay down |
| Required third-party accounts | ≤ 2 | 2 (Anthropic + LangSmith) — at the ceiling |

---

## 3. Capacity Model (What)

For a self-hosted solo app the classic RPS math is trivially satisfied — stated once for honesty, then set aside:

> 1 user × ~30 chat turns/day × (1 supervisor run + ~2 subagent runs + memory-server calls) ≈ a few hundred LLM calls and low-thousands of Postgres writes per day. **One Postgres 16 container sustains this with >1000× headroom; the first saturating component is the LLM provider's rate limit, not anything in this stack.** Nothing in this document is motivated by load.

The real scaling axis for a self-setup application is **number and diversity of installations**:

| Quantity | Value | Implication |
|---|---|---|
| Installations | 1 → ~10–50 (friends/early adopters) | Every manual setup step is multiplied by N; every environment quirk (macOS vs Linux, occupied ports, old Docker) is a support ticket |
| Setup attempts per installation | should be 1 | Each failure class in the install funnel cuts the success rate multiplicatively |
| LangSmith traces | ~5–10 per chat turn (supervisor + per-agent projects) → ~300/day solo | Free tier is 5,000 traces/month — adequate for light solo use, *tight* for a heavy user (~166/day budget). Worth a README note, not an architecture change. |

---

## 4. Architecture (How)

### Logical view — what actually exists (it's further along than CLAUDE.md's "implementation pending")

```mermaid
flowchart LR
    B[Browser] -->|useStream / REST + X-Harness-User| FE[Next.js 15 frontend :3000]
    FE -->|"NEXT_PUBLIC_API_URL (baked at build!)"| BE[LangGraph Server runtime :2024→8000]
    BE -->|checkpoints + control plane, SQL| PG[(Postgres 16 pgvector)]
    BE -->|run-stream pub/sub| RD[(Redis 7)]
    BE -->|MCP streamable HTTP + bearer| MEM[memory-server :8765]
    MEM -->|SQL| PG
    BE -->|host.docker.internal| OLL[Ollama on host]
    BE -->|traces| LS[LangSmith cloud]
```

### The setup funnel — where a new user succeeds or dies

```mermaid
flowchart TB
    A[git clone] --> S[./scripts/setup.sh]
    S --> P{Docker preflight}
    P -->|fail| X1[clear error ✅]
    P --> K[prompt for keys]
    K -->|blank required key| K
    K --> W[docker compose up --build --wait]
    W -->|"❌ key invalid → discovered only here, after ~10 min"| F1[cryptic runtime crash]
    W -->|"❌ port 5432/3000/2024 taken"| F2[compose bind error]
    W -->|"⏱ source build: uv sync + next build"| H[stack healthy]
    H --> UI[open :3000 → empty thread list]
    UI --> M[manually create agent + system prompt]
    M --> C[first chat 🎉]
```

The script (this branch) already solves the top of the funnel well: Docker preflight, re-runnable `.env` management, required-key loop, `--wait` with a timeout, friendly next-steps text. The remaining failures cluster in three places: **key validity discovered too late**, **environment conflicts not preflighted**, and **the empty-state cliff after boot**.

### Layer table (self-setup lens)

| Layer | Responsibility | Self-setup state | Failure mode for a new user |
|---|---|---|---|
| Distribution | get runnable artifacts onto the machine | ❌ builds from source in compose (`build:` on 3 services) | 8–15 min first boot; build failures on odd platforms |
| Configuration | keys, URLs, secrets | ⚠️ `.env` + interactive script; frontend config **baked at image build** (`NEXT_PUBLIC_*` as Dockerfile args, read in [env.ts](frontend/lib/env.ts)) | can't change ports/host without rebuilding the frontend image; blocks prebuilt-image distribution |
| Bootstrap | DB, migrations, seeds | ✅ strong: init script creates `memory` DB, tiny migration runner, memory-server autoseeds facts | no equivalent seed for *agents* — app boots empty |
| Secrets | provider keys, service auth | ⚠️ env-var refs only (locked, good) but `MEMORY_SERVER_BEARER_TOKEN` defaults to `dev-token-change-me` and Postgres is `harness/harness` on a **host-published** :5432 | silently insecure defaults persist forever |
| Runtime resilience | staying up | ⚠️ healthchecks ✅, but no `restart:` policies; documented "reset" is `down -v` (destroys all data) | host reboot = dead app; troubleshooting advice is destructive |
| Onboarding UX | first-run guidance | ⚠️ in progress (this branch); `/providers` endpoint already reports key status — good hook | empty thread list, no in-app pointer to "create an agent first" |

---

## 5. Key Decisions (mini-ADRs) (Why)

### ADR-A: Keep the LangGraph production runtime (and its LangSmith key requirement)
- **Context:** the `langchain/langgraph-api` image refuses to boot without `LANGSMITH_API_KEY` — the single largest third-party friction for self-setup.
- **Options:** (a) keep it and streamline the key flow; (b) fall back to `langgraph dev` for a "lite" install; (c) rebuild the runtime as a custom Starlette host of the compiled graph.
- **Decision:** **(a).** (b) loses Postgres-backed threads and the branching/time-travel UX (already documented as broken under `dev`); (c) is a rebuild-class change that re-opens a locked decision for marginal gain. Mitigation: setup.sh validates the key with a cheap API call *before* `compose up`, and the README already sells the free tier well.
- **Revisit-trigger:** LangChain ships a keyless/self-license mode for the runtime image, or the install success rate shows key-signup as the dominant drop-off.

### ADR-B: Distribute prebuilt images; keep source builds for dev
- **Context:** three `build:` stanzas make every new user compile the app. This is distribution, **not** the deferred "Cloud Deploy" item (no hosting, no managed Postgres, no public endpoint — `DEFERRED.md`'s cloud-deploy trigger is untouched).
- **Options:** (a) status quo; (b) publish `ghcr.io/…/manix-{backend,frontend,memory-server}` via GitHub Actions on tag, compose defaults to `image:` with `build:` kept behind a `docker-compose.dev.yml` override.
- **Decision:** **(b).** One-way-door check: none — image names and a CI workflow are fully reversible.
- **Consequence:** forces ADR-C (the frontend image must stop baking config).
- **Revisit-trigger:** n/a; this is the standard pattern.

### ADR-C: Frontend config moves from build-time to runtime
- **Context:** `NEXT_PUBLIC_API_URL` / `NEXT_PUBLIC_OWNER_ID` / `NEXT_PUBLIC_ASSISTANT_ID` are Dockerfile build args inlined into the JS bundle. A prebuilt image would hard-code `http://localhost:2024` forever.
- **Options:** (a) same-origin reverse proxy — Next.js `rewrites()` proxies `/api/graph/*` → `backend:8000`, so the browser only ever talks to `:3000` and the API URL disappears from client config entirely; (b) a tiny `GET /runtime-config` route the client fetches at load, backed by container env.
- **Decision:** **(a) preferred** — it also stops publishing the backend to the host at all (smaller attack surface, one fewer port to conflict) and simplifies the mental model to "open localhost:3000, that's the app." (b) is the fallback if the streaming SDK fights the proxy (verify `useStream` SSE/WebSocket behavior through the Next proxy before committing; if it buffers, use (b) for the stream URL only).
- **Revisit-trigger:** multi-host deployment (frontend and backend on different origins) — then (b) generalizes better.

### ADR-D: Seed a starter agent on first boot
- **Context:** memory-server already autoseeds facts (`MEMORY_AUTOSEED_IF_EMPTY`); agents have no equivalent, so the app boots into a dead-end empty state.
- **Decision:** mirror the same pattern — `HARNESS_AUTOSEED_AGENT=true` (default): on lifespan startup, iff the owner has zero agents, insert one `general-assistant` agent config (Anthropic provider, sensible system prompt, `subagent_enabled=true`, a couple of builtin tools). Idempotent, deletable, off-switchable — identical semantics to the memory seed, so it's a pattern extension, not new machinery.
- **Revisit-trigger:** a real onboarding wizard replaces the need for a default agent (keep the seed anyway as the zero-click path).

### ADR-E: Generated secrets, quiet ports
- **Context:** `dev-token-change-me` bearer token; Postgres `harness/harness` published on host `:5432` (the most commonly occupied port on a dev machine); memory-server published on `:8765` though only the backend calls it.
- **Decision:** setup.sh generates the bearer token (`openssl rand -hex 32`) and a Postgres password into `.env` on first run; compose stops publishing `5432` and `8765` (services talk over the compose network; a commented-out `ports:` block documents how to re-expose for `psql`). This removes both a port-conflict failure class and a default-credential smell in one move.
- **Revisit-trigger:** none — strictly better for turnkey.

---

## 6. Scalability Plan

- **Load scalability:** non-issue at solo scale (see §3). The two real horizontal-scale blockers — filesystem-resident skills and in-process supervisor/subagent cache invalidation — are already correctly catalogued in `DEFERRED.md` with triggers ("second backend replica"). Nothing to add; do not implement early.
- **Installation scalability (the axis that matters):** the bottleneck is *setup success rate*. Each fix below removes a multiplicative failure class: prebuilt images (build failures, slow boots), pre-boot key validation (the #1 documented boot failure per README's own troubleshooting section), port hygiene (bind conflicts), restart policies (post-reboot "it broke").
- **What breaks at 10×:** at ~50 installs, "edit `.env` and restart to add an MCP token" and "upgrade = `git pull && compose up --build`" become the support burden. A versioned upgrade path (pull new image tags + auto-migrations, which the migration runner already supports) covers it — worth a `scripts/upgrade.sh` when you actually have external users.

## 7. Reliability & DR

- **SLO:** informal "it should be up when I sit down" ≈ 99% — appropriate; a single Docker host can hit this **only with restart policies**, which are currently absent. Add `restart: unless-stopped` to all five services (one-line-each change, largest reliability gain available).
- **Failure behavior:** healthchecks + `depends_on: condition: service_healthy` give correct startup ordering; memory feature already degrades (no OpenAI key → silent no-op) rather than cascades — good design worth repeating for LangSmith tracing if it ever becomes optional.
- **RTO/RPO (Recovery Time/Point Objective — how fast you're back, and how much data you can lose):** currently **RPO = ∞** — no backup of `pgdata`, and the README's canonical fix-it advice is `docker compose down -v`, which erases every thread, checkpoint, and memory. Baseline tier fix: a `scripts/backup.sh` running `pg_dump` of both DBs to a timestamped file (+ documented restore), and rewording troubleshooting so the destructive reset is the *last* resort, clearly labeled. For a personal-memory product, silent total data loss is the single worst reliability property the project currently has.
- **Region strategy:** single machine, by design. Not applicable until cloud deploy un-defers.

## 8. Cost: what a self-setup user pays

Infra is $0 (their own machine). The costs are API keys — all figures live-sourced this session:

| Driver | Price (sourced) | Solo monthly estimate | Note |
|---|---|---|---|
| Anthropic — supervisor `claude-haiku-4-5` | $1 / $5 per MTok in/out ([reference, cached 2026-06-24](https://platform.claude.com/docs/en/pricing.md)) | ~$1–5 | ~30 turns/day at a few K tokens/turn; subagent models chosen per-agent may dominate |
| LangSmith — **required to boot** | Free Developer tier: 5,000 traces/mo, 14-day retention ([langchain.com/pricing](https://www.langchain.com/pricing)) | $0 (tight for heavy use — ~166 traces/day) | Plus is $39/seat + $2.50/1K overage if outgrown |
| OpenAI — memory embeddings `text-embedding-3-small` | $0.02 per MTok ([openai docs](https://developers.openai.com/api/docs/models/text-embedding-3-small)) | ≈ $0.01 | genuinely negligible; the key requirement, not the cost, is the friction |

**Verdict:** the money story is already excellent for self-setup; the *account-creation* story (two mandatory signups) is the cost that hurts. Keep OpenAI optional (it is), keep the LangSmith requirement but sell it in-flow (setup.sh already links the signup page — good), and add a one-line README note about the 5K-trace budget so heavy users aren't surprised by trace throttling.

## 9. Decoupling & Contracts

| Boundary | Contract | Assessment |
|---|---|---|
| frontend ↔ backend | REST + LangGraph SDK stream, `X-Harness-User` header | Clean; ADR-C makes the origin coupling explicit instead of baked |
| backend ↔ memory-server | MCP over streamable HTTP + bearer token | Best boundary in the system — already a standalone, independently deployable service (ADR-0001 paying off) |
| backend ↔ Postgres | two logical DBs (`harness`, `memory`) in one engine | Acceptable coupling for one host; schemas don't overlap |
| control plane ↔ graph runtime | in-process custom routes via `langgraph.json#http` | Deliberate (locked decision); fine |

Sync chains are ≤2 hops everywhere on the request path. No action.

## 10. Observability & Traceability

LangSmith from day one + structlog JSON is above-par for a project this size. The self-setup gap is **operator-facing, not developer-facing**: when boot fails, the new user's only tool is `docker compose logs` archaeology. Two cheap additions: (1) setup.sh tails and pattern-matches the backend log on failure (it already prints generic causes — make it grep for the actual ones: `LANGSMITH`, `DATABASE_URI`, auth errors); (2) a `/healthz`-style aggregate on the backend that the frontend can render as a status banner ("memory server unreachable", "no provider keys configured") — the `/providers` endpoint is already half of this.

## 11. Agent-Readiness

The control plane is REST with header auth — machine-callable today (the README even documents the `curl` + `X-Harness-User` pattern). The memory server is *already* an MCP server, which is the strongest possible answer to this dimension. Gaps are minor: no OpenAPI/JSON-Schema published for the control-plane routes, and header-based identity assumes a trusted network (fine solo; becomes the NextAuth work item already deferred). Score-moving work here is not justified for v-next.

## 12. Rubric Scores & Ranked Roadmap

| Dimension | Score | Evidence | Biggest gap |
|---|---|---|---|
| Scalability | 3 | Single replica by design; blockers correctly deferred with triggers in `DEFERRED.md`; >1000× headroom for the modeled load | None actionable now (by design) |
| Cost-effectiveness | 4 | $0 infra, Haiku-class supervisor, free-tier observability, optional embedding key | Two mandatory account signups |
| Reusability | 3 | Skill packs, standalone MCP memory server, clean control-plane routes | Frontend image not reusable (baked config); no published images |
| Security | 3 | Env-var-only secrets (locked, good); bearer-auth boundary | `dev-token-change-me` default, `harness/harness` on published :5432, spoofable identity header (accepted, solo) |
| Decoupling | 4 | MCP boundary, ≤2-hop sync chains, per-thread config snapshot | — |
| Reliability & failure design | 2 | Healthchecks ✅ but no `restart:` policies, RPO = ∞, destructive reset as documented remedy | Backups + restart policies |
| Observability | 4 | LangSmith day-one, structlog, per-agent projects | No operator-facing failure surface for the setup user |
| Agent-readiness | 3 | REST control plane, memory already MCP | No published schemas (defer) |

### Top changes, force-ranked by impact ÷ effort

| # | Change | Moves | Effort | What it unlocks |
|---|---|---|---|---|
| 1 | **setup.sh hardening**: validate `ANTHROPIC_API_KEY` (cheap `GET /v1/models` ping) and `LANGSMITH_API_KEY` *before* `compose up`; generate bearer token + PG password; preflight ports 3000/2024 (and 5432 while still published) | install-funnel success rate | ~0.5–1 day | Kills the "10-minute boot then cryptic key crash" — the README's own #1 troubleshooting entry |
| 2 | **Compose hygiene**: `restart: unless-stopped` on all services; stop publishing `:5432`/`:8765`; `scripts/backup.sh` (`pg_dump` both DBs) + non-destructive troubleshooting copy | Reliability 2→4, Security 3→3.5 | ~0.5 day | Survives reboots; ends silent-total-data-loss exposure |
| 3 | **First-run experience**: seed `general-assistant` agent iff owner has none (mirror `MEMORY_AUTOSEED_IF_EMPTY`); frontend empty-state → guided "create your first agent" flow driven by `/providers` (this branch's raison d'être) | first-run funnel | ~2–3 days | Boot → useful chat in one click instead of prompt-authoring homework |
| 4 | **Prebuilt images + runtime frontend config** (ADR-B + ADR-C): GHCR publish via Actions; compose defaults to `image:` with dev `build:` override; Next.js same-origin proxy replaces baked `NEXT_PUBLIC_API_URL` | Distribution, Reusability 3→4 | ~2–3 days incl. CI + proxy verification | Clone-to-running in ~2–3 min on any machine; is the precondition for ever sharing this beyond your own box |
| 5 | **Doc truth-up**: CLAUDE.md still says "Implementation pending" and shows the pre-v1.1 `transfer_to_*` design; a self-setup user (and every future Claude session) reads stale ground truth | trust, agent-effectiveness | ~1 hour | Docs match the shipped v1.5 reality |

Sequencing note: #1–#3 are independent and can land this branch; #4 depends on the ADR-C proxy verification; none touch `DEFERRED.md` items (prebuilt images ≠ cloud deploy — hosting, managed Postgres, and public endpoints all stay deferred).

## 13. Stakeholder Pre-Read

Not applicable — personal project, no external sign-off stakeholder.

---

## Where this design is weakest

Honesty section: even after all five changes, **the LangSmith boot requirement remains a mandatory third-party signup you don't control** — if LangChain changes the free tier or the licensing check, every installation breaks at once, and the only real escape hatches are a degraded `langgraph dev` mode or a runtime rebuild. Second, the identity model (a spoofable `X-Harness-User` header with no network auth on the control plane) is fine on localhost but means "self-setup" must never quietly become "expose port 3000 to the internet" — the README should say so explicitly until NextAuth un-defers. Third, this evaluation trusted the deferred-items log rather than re-auditing the supervisor/subagent internals; if routing quality or HITL correctness regressed since v1.5, that's outside this document's evidence base.
