# Manix Experience Architecture — User-Friendly by Design

**Mode:** DESIGN (CTA skill) · **Date:** 2026-07-16 · **Branch:** `feat-onboarding-experience`
**Question asked:** *"Architect this so that we will have an application which is user friendly."*
**Companion doc:** [2026-07-16-self-setup-architecture-evaluation.md](../reviews/2026-07-16-self-setup-architecture-evaluation.md) — owns the *install* funnel (setup.sh hardening, compose hygiene, prebuilt images). This document designs everything from the first rendered pixel onward: first run, daily use, failure, and recovery.

---

## 0. Executive Summary

- **Verdict:** build the experience layer as **guided surfaces, not a wizard** (Candidate A below): one machine-readable system-status contract on the backend, consumed by a status banner, designed empty states, an error taxonomy, and a seeded starter agent. No new routes, no onboarding state machine, no gating.
- **Biggest lever:** a single `GET /system/status` readiness contract. Every guidance surface (banner, empty states, error cards, setup script, future CLI) reads the same truth instead of each inventing its own probe.
- **Cost:** ~5–7 solo build-days across three independent phases; $0 added run cost for users (verified live: supervisor stays on Haiku 4.5 at $1/$5 per MTok; LangSmith free tier unchanged).
- **Biggest risk:** user-friendliness is unmeasurable here by design — a self-hosted app has no telemetry, so we substitute a scripted first-run smoke test and dogfooding checklists for funnel analytics.
- **First action:** Phase 1 — seed the `general-assistant` agent + ship `GET /system/status` + the chat empty-state card (2–3 days, lands on this branch).

---

## 1. Context & Assumptions (What)

**Who "the user" is.** Two people, in order of priority:

1. **The owner** (daily driver) — friendliness = no dead ends, failures explained in-app, recovery never destructive.
2. **A technical friend self-setting up** (the companion eval's persona) — friendliness = healthy stack → first useful conversation with zero documentation reads.

**What already exists and is good.** The chat surface is genuinely strong: streaming, optimistic sends, skeletons (no bare spinners — a locked engagement-layer rule), the Activity Timeline showing *which* specialist did *what*, Ask-User chip cards, inline HITL (human-in-the-loop) approval, time-travel forking, and an inline Test panel in the agent form. This design **adds guidance around** those surfaces; it does not redesign them.

**Assumptions (stated so they're correctable):**

- The eval's roadmap items #1 (setup.sh hardening), #2 (compose hygiene + backups), #4 (prebuilt images) proceed as planned — this doc depends on but does not re-design them.
- Solo mode stays; no NextAuth; no telemetry/analytics collection (self-hosted privacy posture).
- All locked decisions in `CLAUDE.md` hold. Two are load-bearing for this design: **env-var-only secrets** (which kills the most tempting wizard feature — in-app API-key entry) and **lock-config-per-thread** (which the first-run flow must not violate).
- Adjacent `DEFERRED.md` items stay deferred: `@agent-name` direct addressing, semantic routing, question-history rendering. Where a UX gap maps to one, this doc names the trigger instead of implementing it.

---

## 2. Requirements (What)

**Functional:**

- **F1 — First-run path:** a brand-new install reaches a useful first reply in one click (no prompt-authoring homework).
- **F2 — System status visible in-app:** provider keys, memory server, and agent registry state are readable from the UI, not just `docker compose logs`.
- **F3 — No dead ends:** every empty state names its next action; every list screen with zero items explains what the thing *is* and how to get one.
- **F4 — Failures explained:** every *known* failure class renders a plain-language card with a non-destructive remedy. Unknown failures show the raw error plus where to look.
- **F5 — Recovery reachable:** backup/restore and "something's wrong" guidance are discoverable from the UI, and the destructive reset (`down -v`) is never the first remedy shown.

**Non-functional (numeric targets):**

| Target | Value | Today |
|---|---|---|
| Healthy stack → first useful reply | ≤ 3 min, 1 click | 5–10 min (manual agent creation) |
| Dead-end screens (empty state with no CTA) | 0 | ≥ 3 (chat empty thread list, skills empty, agents empty) |
| Known failure classes rendered as explained cards | ≥ 5 classes | 0 (raw stream errors / silent no-ops) |
| New mandatory third-party signups introduced | 0 | — (stays at 2: Anthropic + LangSmith) |
| Build budget | ≤ 1.5 solo-weeks | — |

**Dominant constraint** (per design-process §1): **team capacity** — one builder, evenings-and-weekends cadence — compounded by **first-session friction** as the adoption killer. Not scale, not latency, not dollars. Every decision below is right-sized to that: prefer additive surfaces over new state machines, derived state over migrations, patterns already in the codebase over new machinery.

---

## 3. Capacity Model (What)

Load capacity is settled in the eval (§3: >1000× headroom, the LLM provider rate limit saturates first) and nothing here changes it. The capacity math that *does* bind an experience layer is **surface area × states**:

> 8 routes (`/chat`, `/chat/[id]`, `/agents`, `/agents/new`, `/agents/[id]`, `/skills`, `/skills/[id]`, `/settings`) × 4 states each (loading / empty / error / ready) = **32 states to design**. Roughly 14 exist today (all ready states, chat loading skeletons, form saving states). The gap — ~18 undesigned states — is the concrete backlog this document turns into a pattern instead of 18 one-off decisions.

Growth axis: every future route ships its 4 states as a convention (enforced in §12), so the backlog never re-accumulates.

---

## 4. Architecture (How)

### 4.1 The journey being designed (logical view)

```mermaid
stateDiagram-v2
    [*] --> Installing : git clone + setup.sh
    Installing --> Healthy : compose --wait ✓ (eval owns this)
    Healthy --> FirstRun : open :3000, zero user threads
    FirstRun --> DailyUse : first reply received
    DailyUse --> Degraded : provider auth fails / memory down / Ollama unreachable
    Degraded --> DailyUse : remedy applied (key fixed, service restarted)
    DailyUse --> Recovery : host reboot / upgrade / "it broke"
    Recovery --> DailyUse : restart policies + backup restore (eval #2) + status surfaces (this doc)
```

The eval owns `Installing → Healthy`. This design owns the three loops after it: **FirstRun**, **Degraded**, **Recovery** — and the rule that no state in any loop is a dead end.

### 4.2 The experience layer (logical components)

Three components, all additive:

| Component | Responsibility | Contract with neighbors | Failure mode |
|---|---|---|---|
| **Readiness contract** — `GET /system/status` | One aggregate answer to "what works right now?" | JSON over the existing control plane; consumed by frontend, setup.sh, any MCP client | If *it* is down, the backend is down — frontend falls back to a generic "backend unreachable" card |
| **Guidance surfaces** — banner, empty states, error cards, first-run card | Render readiness + known-failure classes as next actions | Read `/system/status` + typed stream errors; never probe services directly | Worst case: stale banner for one poll interval (~30s) |
| **Seeds** — `general-assistant` agent (eval ADR-D), one example skill | Guarantee the app is never empty on first open | Same pattern as `MEMORY_AUTOSEED_IF_EMPTY`: idempotent, off-switchable, deletable | Seed insert fails → log + boot anyway (first-run card still guides manual creation) |

### 4.3 The readiness contract (the one new backend piece)

Extends the existing `/providers` endpoint (which already reports key status — the hook the eval spotted) into a single aggregate:

```jsonc
// GET /system/status  — no auth beyond the existing X-Harness-User header
{
  "backend": "ok",
  "db": "ok",
  "memory_server": "ok" | "unreachable" | "no_embedding_key",   // degrades, never blocks
  "providers": [
    {"name": "anthropic", "key_set": true,  "last_auth_error": null},
    {"name": "openai",    "key_set": false, "last_auth_error": null},
    {"name": "ollama",    "key_set": true,  "last_auth_error": "connection refused (host.docker.internal:11434)"}
  ],
  "agents": {"total": 1, "seeded_only": true},   // drives first-run detection
  "threads": {"total": 0}
}
```

`last_auth_error` is populated passively — when a chat run fails with a provider auth/connection error, the backend records it (in-process, per-provider, latest-only) so the *next* status poll explains what just went wrong. No new table; it's ephemeral operational state, not business data.

### 4.4 First-run flow (physical view of the FirstRun loop)

```mermaid
flowchart TB
    OPEN[User opens :3000] --> POLL["frontend polls GET /system/status"]
    POLL --> Q{"agents.seeded_only && threads.total == 0 ?"}
    Q -- yes --> CARD["Chat empty-state: FirstRunCard<br/>• 'Meet your assistant' intro<br/>• 3 suggested starter prompts (one-click send)<br/>• links: create an agent → /agents/new, add a skill → /skills"]
    Q -- no --> NORMAL[Normal thread list / most-recent thread]
    CARD -->|click a suggested prompt| SEND["optimistic send → seeded general-assistant answers<br/>(Activity Timeline shows the routing — the product demos itself)"]
    SEND --> DAILY[DailyUse]
    POLL --> BANNER{any provider key_set=false with agents using it?<br/>memory_server != ok?}
    BANNER -- yes --> STRIP["SystemStatusBanner (dismissible, non-blocking)<br/>e.g. 'Memory is off — add OPENAI_API_KEY in .env and restart to enable recall'"]
```

**First-run state is derived, never stored** (`seeded_only && zero threads`), so it needs no migration, survives `down -v` correctly (a reset user is a first-run user again), and disappears organically the moment real usage exists.

### 4.5 Error taxonomy (the Degraded loop)

Five known failure classes, each mapped to an in-chat or banner card with a remedy. This is a frontend `errorTaxonomy.ts` mapping + small backend error-shaping, not new infrastructure:

| Class | Detected via | Card copy pattern (plain language + non-destructive remedy) |
|---|---|---|
| Provider auth failure | stream error / `last_auth_error` | "Your Anthropic key was rejected. Check `ANTHROPIC_API_KEY` in `.env`, then `docker compose restart backend`." |
| Provider rate limit | stream error code | "Anthropic is rate-limiting requests. Wait a minute and retry — nothing is broken." |
| Ollama unreachable | connection error to `host.docker.internal` | "Can't reach Ollama on your machine. Is it running? (`ollama serve`) — Linux users see README §Ollama." |
| Memory server down / keyless | `/system/status` | "Memory is off — agents work fine, they just won't recall facts about you. Add `OPENAI_API_KEY` to enable." |
| Backend unreachable | fetch failure | "Backend isn't responding. `docker compose ps` to check, `docker compose logs backend` to see why." |

Unknown errors keep the current raw rendering, plus one constant line: "Logs: `docker compose logs -f backend`." The taxonomy is additive — each new observed failure class becomes one new entry.

### 4.6 Route-level empty states (the No-Dead-Ends rule)

| Route | Empty state today | Designed empty state |
|---|---|---|
| `/chat` (no threads) | blank list | FirstRunCard (§4.4) or, post-first-run, "Start a conversation" + suggested prompts |
| `/agents` (seeded only) | grid of 1 | Seeded agent card + a ghost "＋ Create a specialist" card with 2–3 example agent ideas (movie recommender, research assistant) |
| `/skills` (none) | blank list | One seeded example skill + one-paragraph "what a skill is" + "New skill" CTA |
| `/settings` | form | unchanged, plus a read-only key-status section rendered from `/system/status` (names which env vars are set — never the values) |

---

## 5. Key Decisions (mini-ADRs) (Why)

### ADR-1: One aggregate status endpoint, not per-surface probes
- **Options:** (a) each surface fetches what it needs (`/providers` here, a memory ping there); (b) one `GET /system/status` aggregate.
- **Decision:** **(b).** One contract means the banner, empty states, setup.sh (which can curl it post-boot instead of pattern-matching logs), and any future CLI/agent read identical truth. It's also the eval §10's missing "operator-facing failure surface," delivered once.
- **Revisit-trigger:** the aggregate grows past ~10 fields or starts needing per-field polling rates — then split.

### ADR-2: First-run state is derived, not persisted
- **Options:** (a) `onboarding_completed` flag in `users`; (b) derive from `seeded_only && threads.total == 0`.
- **Decision:** **(b).** No migration, idempotent, correct across resets, and cannot drift (a stored flag lies the moment someone wipes volumes but keeps the DB, or vice versa). One-way-door check: none — a flag can be added later without unwinding anything.
- **Revisit-trigger:** multi-user (per-user onboarding progress genuinely needs storage).

### ADR-3: Guided surfaces over an onboarding wizard — *the candidate decision, argued in §6*

### ADR-4: Suggested prompts over a pre-written welcome thread
- **Options:** (a) seed a fake "welcome conversation" thread; (b) empty-state card with one-click starter prompts.
- **Decision:** **(b).** A seeded thread is synthetic data in the same store as real conversations — it pollutes thread lists, time-travel history, and memory extraction, and it violates the spirit of lock-config-per-thread (a thread that no user started, snapshotting a config no user chose). Starter prompts produce a *real* first thread through the *real* pipeline — the Activity Timeline then demos the product's own value on turn one.
- **Revisit-trigger:** none foreseen.

### ADR-5: Passive `last_auth_error` capture instead of active key validation in the backend
- **Options:** (a) backend actively pings each provider on a schedule; (b) record the latest auth/connection error observed on real traffic, surface on next status poll.
- **Decision:** **(b)** for the runtime (zero extra API calls, no scheduler, no cost) — while **active** validation lives exactly once, in setup.sh *before* boot (eval roadmap #1), where it kills the ten-minute-boot-then-crash failure. Two mechanisms, each in the layer where it's cheap.
- **Revisit-trigger:** users report confusion that a *fixed* key still shows the old error until the next chat attempt — then add a "test now" button on `/settings` that does one active probe.

---

## 6. The Two Candidates & Recommendation

### Candidate A — Guided surfaces (pragmatic default) ✅ recommended

Everything in §4: readiness contract + banner + empty states + error taxonomy + seeds. No new routes, no gating, no stored onboarding state. Estimated **5–7 build-days**.

### Candidate B — Wizard-led onboarding (constraint-optimized for first-session polish)

A dedicated `/onboarding` route: welcome → key check → "create your first agent" (guided form with templates) → first message, gating `/chat` until complete.

```mermaid
flowchart LR
    W1[Welcome] --> W2["Key status check<br/>(read-only — see below)"] --> W3["Pick a starter agent template<br/>movie / fitness / research"] --> W4[First message] --> CHAT["/chat unlocked"]
```

**Why B loses, concretely:**

1. **Its most valuable step is forbidden.** The step that would justify a wizard — *entering API keys in the UI* — violates the locked env-var-only secrets rule (keys would have to transit and persist server-side). A wizard that can only *display* key status is a status banner with extra ceremony.
2. **Gating punishes the wrong people.** After `down -v` (the documented reset), the owner — a returning expert — would be walled behind their own wizard. Derived first-run state (ADR-2) can't express "completed once, reset since" without the stored flag B requires.
3. **2–3× the build cost** (route, step machine, template gallery, gating logic, skip paths) for the same terminal outcome Candidate A reaches with a seed + one card: a first successful message.
4. Template-gallery value is real but severable — agent templates can be added to `/agents/new` later without any wizard around them.

**Switch trigger:** the audience shifts non-technical (people who won't touch `.env`), or dogfooding shows new users still not reaching a first reply within 3 minutes despite Candidate A. If B is ever built, build only steps W3–W4 and never gate returning users.

---

## 7. Scalability Plan

- **Load:** unchanged; see eval §3/§6. Nothing here adds a per-request cost beyond one lightweight status poll (~2 req/min per open tab).
- **What breaks at 10× agents (~30):** two experience failures arrive together — supervisor routing quality degrades (the `DEFERRED.md` semantic-routing trigger: >10–15 agents) and users lose track of *which* specialist to expect. The UX escape hatch is the already-planned `@agent-name` mention syntax; its trigger ("user reports frustration with supervisor's choices") should be watched via the Activity Timeline's routing visibility. **Do not implement early** — this doc just wires the tripwire: routing complaints are the signal.
- **What breaks at 10× surfaces:** empty-state and error-card drift as routes multiply. Prevented by convention, not code: §12's four-states rule per new route, and the error taxonomy as the single registry of known failures.
- **Banner fatigue:** at >3 concurrent degradations the banner becomes noise — it collapses to one line ("2 issues — see Settings") past two entries. Designed now because it's a one-conditional cost.

## 8. Reliability & Failure UX

The eval owns the mechanics (restart policies, `backup.sh`, non-destructive troubleshooting copy — its roadmap #2). This design adds the **surfacing** so those mechanics are discoverable:

- **SLO framing for the experience:** "every failure the system can name, the UI explains within one poll interval (≤30s), with a remedy that does not destroy data."
- **Degrade, don't cascade** is already the backend's posture (memory no-ops without its key). The error taxonomy (§4.5) makes each degradation *legible* — silent no-op becomes a labeled, dismissible state.
- **Recovery surfaces:** `/settings` gains a "Data" section — last backup time (reads a timestamp `backup.sh` writes), a copyable backup command, and restore instructions. The destructive reset appears only there, last, in red, labeled "erases every conversation and memory."
- **RTO/RPO:** unchanged from eval §7 (backups are its item); this doc's contribution is making the backup's existence visible so RPO isn't just a script nobody runs.

## 9. Cost

**To the user — verified live this session (skill rule: no pricing from memory):**

| Driver | Price (sourced today) | Solo monthly | Change from this design |
|---|---|---|---|
| Anthropic supervisor + seeded agent (Haiku 4.5) | $1 / $5 per MTok in/out ([Anthropic pricing docs](https://platform.claude.com/docs/en/about-claude/pricing), [anthropic.com/claude/haiku](https://www.anthropic.com/claude/haiku)) | ~$1–5 | none — seeded agent uses the same key the user already provides |
| LangSmith (required to boot) | Free Developer tier: 5,000 traces/mo, 14-day retention; $2.50/1K overage; Plus $39/seat ([langchain.com/pricing](https://www.langchain.com/pricing)) | $0 | none — status polling is not traced |
| OpenAI embeddings (optional memory) | unchanged, ~pennies (see eval §8) | ≈$0.01 | none |

**To the owner — the real currency is build-days:**

| Phase | Contents | Effort |
|---|---|---|
| 1 — First run | agent seed (mirror `MEMORY_AUTOSEED_IF_EMPTY`), `GET /system/status`, FirstRunCard + suggested prompts | 2–3 days |
| 2 — Degraded loop | SystemStatusBanner, `errorTaxonomy.ts` + stream-error shaping, `last_auth_error` capture | 2 days |
| 3 — No dead ends + recovery | `/agents` + `/skills` empty states, example skill seed, `/settings` key-status + Data section | 1–2 days |

**Verdict:** ship all three phases (≤7 days total, each independently landable). Nothing here justifies cutting scope to save money — the dollar cost is zero and the effort is small because every piece reuses an existing pattern (memory autoseed, `/providers`, engagement-layer components).

## 10. Decoupling & Contracts

- **One new contract:** `GET /system/status` (§4.3). The frontend's guidance surfaces depend *only* on it plus typed stream errors — no component probes Postgres, the memory server, or providers directly. Sync chains stay ≤2 hops (browser → backend → dependency).
- **Seeds are data, not code paths:** the seeded agent is an ordinary `agent_configs` row; every downstream system (supervisor registry, lock-config-per-thread, HITL, timeline) treats it identically to a user-created agent. Zero special-casing is the design's main decoupling win.
- **Error taxonomy is a frontend-owned mapping** over backend error *shapes* (class + provider + message), so copy iterates without backend deploys.

## 11. Observability & Traceability

The honest problem: **a privacy-respecting self-hosted app cannot measure its own funnel.** No analytics will be added. Substitutes, in order of value:

1. **First-run smoke test** (`scripts/smoke.sh` or a pytest marker): boot a fresh stack in CI → poll `/system/status` until `ok` → assert `agents.total ≥ 1` → POST a starter prompt through the real run pipeline → assert a non-empty reply. This converts "is first-run friendly?" from opinion to a green check on every PR.
2. **Structlog milestones:** `first_run.seed_created`, `first_run.first_thread`, `status.auth_error_captured` — greppable when helping a friend debug over chat, which *is* the support channel at this scale.
3. **LangSmith stays the routing-quality eval surface** (per-agent projects, eval dataset stubs — already wired). Status polling is explicitly untraced to protect the 5K-trace budget.

## 12. Agent-Readiness

`GET /system/status` passes the tool-exposability test by construction: stateless request/response, header auth at the boundary, no UI-coupled logic, trivially machine-readable — it's as useful to a future MCP client or CLI as to the banner. The seeds ship through the existing REST control plane, so they're equally scriptable. One convention to record in `CONTEXT.md` when this ships: **every new route ships its four states (loading/empty/error/ready), and every new known failure gets a taxonomy entry** — that's the rule that keeps the experience layer from decaying.

## 13. Roadmap & Evolution Path

```mermaid
flowchart LR
    E1["eval #1 setup.sh hardening"] -.independent.-> P1
    P1["Phase 1: seed + /system/status + FirstRunCard"] --> P2["Phase 2: banner + error taxonomy"] --> P3["Phase 3: empty states + recovery surfaces"]
    E2["eval #2 compose hygiene + backup.sh"] -.feeds.-> P3
    P3 --> LATER["later, on trigger:<br/>agent templates in /agents/new<br/>@agent-name mention (DEFERRED.md)<br/>test-now key probe (ADR-5 trigger)"]
```

- Phases 1–3 land on this branch; each is a shippable increment.
- **One-way doors: none.** Every element is additive (one endpoint, frontend components, two seeds, conventions). The only semi-sticky choice is the `/system/status` response shape — version it informally (additive fields only) and it stays cheap.
- On `DEFERRED.md` hygiene: nothing here implements a deferred item. The wizard's rejected key-entry step should be noted under the future NextAuth entry (in-app key management only makes sense once there's real auth); `@agent-name` keeps its existing trigger.

---

## Where this design is weakest

First, **it optimizes the second session it can't see.** Without telemetry, "3 minutes to first reply" is verified once in CI and then assumed; a real user who bounces silently teaches us nothing, and the design accepts that blindness as the price of the privacy posture. Second, **a single seeded generalist under-sells the product's actual thesis** — a *team* of specialists with visible routing. The first-run experience demonstrates chat, not orchestration; the honest fix (seed 2–3 specialists so the timeline shows real fan-out) was rejected to keep first-boot token costs and confusion low, but it means the "wow" is deferred to the user's first self-created agent. Third, **error-taxonomy copy hard-codes operational commands** (`docker compose restart backend`) that will silently rot when the prebuilt-image distribution (eval #4) changes the operational vocabulary — the taxonomy needs a copy pass whenever that lands, and nothing enforces it.
