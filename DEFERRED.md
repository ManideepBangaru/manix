# Deferred Items Log

This file tracks scope intentionally postponed from v1.0. Each item has:
- **Why it was deferred** (the reasoning at lock time, so future-you doesn't second-guess past-you)
- **Trigger** (the condition that should make us re-evaluate)
- **Plan** (how we'd implement when the time comes — already partially designed so it's not a cold start)
- **Schema hooks** (any forward-compat fields that already exist in v1.0)

**Rule:** do not implement anything in this file without explicit owner request. The deferral is intentional. Every item below has been considered and consciously postponed.

---

## Current shipped baseline

We are past v1.0. Treat the items below as deferred *from this baseline*, not from the original scaffold:

- **v1.0** — initial scaffold (supervisor + deepagent subagents + HITL + PostgresSaver + control plane + chat UI).
- **v1.1 (shipped)** — Router-Plan-Dispatch supervisor: structured `PlanLLM { stages: list[list[TaskSpec]] }`, parallel fan-out via `Send` edges, direct `invoke_subagent` dispatch with isolated `checkpoint_ns=sub:<name>:<call_id>`. Entries below that reference "v1.1 supports sequential multi-stage delegation" mean *this is already shipped*.
- **v1.2 (shipped)** — Activity Timeline: `activity_log` channel + persisted subagent transcripts (capped 120 msgs / 4 KB each) + frontend `ActivityTimeline.tsx` / `SubagentCard.tsx`. Entries below referencing "v1.2 ships persisted subagent transcripts" mean *this is already shipped*.
- **Lock-config-per-thread (partially shipped)** — version snapshot + drift warning is live; full historical replay is still in this file (see v1.5 section below).

Anything below that does *not* contradict the above is still deferred.

---

## v1.5 — Routing & Discovery

### Typed inter-stage data channel

**Why deferred.** Supervisor v1.1 supports sequential multi-stage delegation, but stage B receives its dependency on stage A's output only via the router LLM **inlining** what A is expected to produce into B's `task` string. This works for small 2-stage chains and avoids a typed handoff format and a synthesis LLM call, but is brittle for long chains and loses the actual output (B gets the *expected* shape, not A's real reply).

**Trigger.** Any of: chains regularly reach 3+ stages; routing eval shows B-side answers diverge from what A actually produced; users explicitly request "use *that* output, verbatim".

**Plan.** Add a `stage_outputs: dict[int, list[SubResult]]` state slot. `stage_runner` for stage N reads `stage_outputs[0..N-1]` and either (a) renders A's actual content into B's task before dispatch, or (b) introduces typed placeholders in the task spec (`{{stage_0.movie_agent}}`) resolved server-side. Option (a) is simpler and stays in the router's mental model.

**Schema hooks.** None required — `Plan` / `SubResult` shapes already round-trip via state.

### ~~Live token streaming inside running subagent cards~~ — withdrawn

**Status.** Withdrawn by [ADR-0001](docs/adr/0001-subagent-panel-narrates-how-not-what.md). The direction was reversed: instead of plumbing live answer-tokens into the panel, subagent chat models are now tagged `nostream` so their tokens are explicitly omitted from `stream_mode="messages"`. The panel narrates the *how* (agents, stages, tool calls, timing), not the *what* (the answer). Reasoning-block streaming is the v1.5 replacement — see "Reasoning Stream" below.

### Reasoning Stream — per-agent opt-in extended thinking

**Why deferred.** ADR-0001 makes the Activity Panel status-only by default. For subagents whose work is mostly model-internal (not many tool calls), the panel can feel quiet during long runs. Surfacing the model's *reasoning* (Anthropic extended-thinking blocks, OpenAI reasoning summaries — both exposed by LangChain as `content_blocks` of type `"reasoning"`) is the principled way to add liveness without re-introducing answer-text duplication. Deferred because (a) it requires per-agent opt-in (real schema + UI), (b) most subagent models don't support it, (c) it adds latency and token cost, and (d) the v1.0 fix doesn't need it.

**Trigger.** Any of: dogfooding shows the panel feels too quiet for non-tool-heavy subagents; users explicitly ask to see why an agent took 30s before answering; an agent's poor decisions can only be debugged by seeing its reasoning.

**Plan.** Add `reasoning_enabled bool` and `reasoning_budget int?` columns to `agent_configs`. In `subagent_factory.py`, when `reasoning_enabled`, configure the model with provider-appropriate flags (e.g. `thinking={"type": "enabled", "budget_tokens": reasoning_budget}` for Anthropic) **before** applying the `nostream` tag. Extend `_emit_message_chunk` in `subagent_dispatch.py` to detect `content_blocks` of type `"reasoning"` on streamed chunks and emit a new `subagent_reasoning_chunk` event (call_id, delta, node) via the custom-event channel. Frontend reducer adds a `reasoningPreview: string` field to `SubagentRow`; `ActivityPanel` renders it inside the existing per-row container under the tool chips, with natural-growth cap matching the previously-defined ~360px rule (re-introduce the rule in CONTEXT.md when this ships). Agent-form UI gets a toggle + budget slider gated by provider capability detection.

**Schema hooks.** None — additive columns on `agent_configs` only. ADR-0001 enforces that this is the *only* sanctioned path back to streaming text in the panel.

### Semantic-search-then-delegate routing

**Why deferred.** With ≤10 subagents, the supervisor's tool list is small enough that a mini-class model routes accurately. Building semantic search is non-trivial (embeddings, vector store, retrieval evaluation) and would inflate v1 scope without a current pain point.

**Trigger.** Any of: subagent count > 10–15; supervisor latency feels slow on simple queries; observed routing accuracy in LangSmith eval drops below ~85%; system prompt token count climbs past ~3k.

**Plan.** Replace the auto-generated `transfer_to_*` tool list with two tools on the supervisor:
- `find_agent(query: str) -> list[AgentSummary]` — embeds the query, vector-searches against agent descriptions, returns top-3 with name + description + match score
- `transfer_to_agent(agent_id: str, task: str)` — invokes the named subagent

Supervisor prompt is updated to "always call `find_agent` first if you're unsure which agent to use."

**Schema hooks (already present).** None needed; this is a runtime change. We may add an `agent_configs.embedding vector(1536)` column when this lands. Postgres `pgvector` extension would be enabled then.

### `@agent-name` mention syntax for direct addressing

**Why deferred.** Always-supervisor routing covers the common case. Direct addressing is an escape hatch for when the supervisor is wrong, and we don't yet know how often that happens.

**Trigger.** User reports frustration with supervisor's choices, or LangSmith eval shows >10% routing errors.

**Plan.** Frontend chat input parses `@agent-name <message>` and adds a `force_agent` field to the run config. The supervisor's first node checks for `force_agent` and bypasses LLM routing entirely, calling the named agent directly.

**Schema hooks.** None.

---

## v1.5 — Subagent Configuration

### User-configurable sub-sub-agents

**Why deferred.** The deepagent `subagents` parameter takes a list of `{name, description, prompt, tools}` — exposing this in the agent-config form means a nested form-within-a-form, plus tool-picker scoped to sub-sub-agent context. It's a UX rabbit hole for v1. The fixed defaults (`research-agent`, `summarizer`) cover the common cases.

**Trigger.** User wants a domain-specific helper for one of their agents (e.g., a "letterboxd-scraper" sub-sub-agent inside the movie-recommender). Or fixed defaults stop being enough.

**Plan.** Add a `sub_subagents` table: `(parent_agent_id, name, description, prompt, tools_json)`. Frontend gets a "Sub-agents" tab in the agent-config form. The deepagent factory passes the sub-sub-agents list through to `create_deep_agent(subagents=[...])`.

**Schema hooks.** None — clean additive table when the time comes.

### Inline "Test" panel in agent-config form

**Why deferred.** The save-switch-test-switch-back loop is annoying but not blocking for v1.

**Trigger.** Iteration on system prompts feels slow.

**Plan.** Add a side panel to `/agents/[id]` that runs a one-shot conversation against an in-memory build of the current (unsaved) form state. Backend exposes `POST /agents/test` accepting a full agent config payload, building the deepagent transiently, running one user message, returning the response. No persistence.

**Schema hooks.** None.

---

## v1.5 — Lock-config-per-thread strict enforcement

**Why deferred.** The v1.0 docs claim threads snapshot `agent_config_version` at first message and replay through that exact version forever. The v1 implementation snapshots into thread metadata for audit and warns on drift, but does **not** actually load the historical config — it always falls back to the current version because there is no `agent_config_versions` history table. So today the guarantee is "we know when drift happens" not "drift is impossible."

**Trigger.** Any of: a real incident where a mid-thread agent edit changed past behavior in a way the user noticed; we begin charging or sharing agents (where reproducibility matters legally); the `agent.version_drift` warning fires in production logs more than occasionally.

**Plan.**
1. Add `agent_config_versions` table — same columns as `agent_configs` plus `(agent_id, version)` PK; on every PATCH to `agent_configs`, INSERT the *previous* row before bumping version.
2. Mirror for the satellites that affect agent behavior: `agent_skills_versions`, `agent_mcp_servers_versions`, `agent_builtin_tools_versions`. Each keyed by `(agent_id, agent_version, …)`.
3. Refactor `subagent_factory._load_agent_full(agent_id)` → `_load_agent_full(agent_id, version)` reading from the versioned tables when `version != current`.
4. Cache key becomes `(agent_id, version)` — already is. Just plumb the snapshot version through `make_transfer_tool` (the helper exists, it's just ignored on the load side).

**Schema hooks (already present).** `agent_configs.version` column is bumped on every PATCH; `subagent_as_tool._ensure_version_snapshot` already writes the snapshot to thread metadata; `make_transfer_tool` already passes a `snapshot_version` variable through.

---

## v1.5 — HITL via LangChain `HumanInTheLoopMiddleware`

**Why deferred.** LangChain v1 (released 2026-04-20) ships a built-in `HumanInTheLoopMiddleware` that interrupts on configured tool calls and supports approve / reject / edit-args decisions natively. This overlaps with the custom HITL wrapper currently in `subagent_as_tool.py`. The wrapper works, its interrupt payload (`{type, agent, tool, args, rationale}`) is wired into `frontend/components/chat/HitlApprovalCard.tsx`, and swapping it out now would require either reshaping the frontend payload or writing a translation layer — both bigger than the win. We migrated to `create_agent` for the import + `system_prompt` rename only; the middleware swap is a separate refactor.

**Trigger.** Any of: we want richer HITL semantics that the wrapper doesn't cover (e.g. `allowed_decisions`, structured `HITLRequest` types from `langchain.agents.middleware.human_in_the_loop`); the wrapper drifts from the underlying `interrupt()` contract as LangGraph evolves; we're touching `HitlApprovalCard.tsx` for unrelated reasons and the cost of co-evolving the payload disappears.

**Plan.**
1. Replace the per-tool wrapping in `subagent_factory.build_subagent` with `middleware=[HumanInTheLoopMiddleware(interrupt_on={...})]` constructed from the same `agent_config.require_tool_approval` flag and per-tool include/exclude rules.
2. Map `HITLRequest` → the existing frontend payload shape in a thin translation, OR update `HitlApprovalCard.tsx` to consume `HITLRequest` directly. Decide based on which is shorter when this lands.
3. Remove the custom async wrapper and its tests; add tests that round-trip an approval via the middleware against `PostgresSaver`.

**Schema hooks (already present).** `agent_configs.require_tool_approval` (bool) and the per-tool flags on `agent_skills` / `agent_mcp_servers` / `agent_builtin_tools` already exist and are exactly what `interrupt_on` wants.

---

## v2 — Time Travel

### Per-step subagent drill-down

**Why deferred.** v1 forks at supervisor message boundaries — same UX as Claude.ai. Per-step drill-down means the user can fork from "step 4 of 7 inside the fitness coach's run" — which requires per-subagent timeline rendering, separate fork semantics, and careful checkpoint scoping. Significant frontend complexity for an unusual use case.

**Trigger.** Supervisor-boundary forking feels too coarse, or you find yourself wanting to "rewind" inside an agent's reasoning.

**Plan.** Each subagent invocation already gets its own checkpoint history (we share the `PostgresSaver`, but each compiled graph has its own thread context). Surface this in the time-travel rail as expandable "subagent runs" — clicking expands to that subagent's per-step timeline. Forking from inside means launching a new supervisor thread that calls the subagent at that specific checkpoint.

**Schema hooks.** None — checkpoint metadata already includes parent thread context.

---

## Future — Persistence & Memory

### Real persistence / semantic memory layer

**Why deferred.** The owner explicitly said "we are going to build this persistence layer later" — it's a separate design exercise. v1 covers the conversation-transcript persistence via `PostgresSaver`, which is what's actually needed for time travel and resuming threads.

**Trigger.** Owner is ready to design the semantic / episodic memory subsystem.

**Plan.** Use LangGraph's `Store` primitive (Postgres-backed), namespaced by `(user_id, agent_id)` for per-agent memories and `(user_id, "shared")` for cross-agent user facts ("user is vegetarian", "user lives in Bangalore"). Each subagent gets a `remember(fact: str)` tool and a `recall(query: str)` tool. Subagent factory wires the store into each deepagent. Supervisor optionally also reads cross-agent facts to improve routing.

**Schema hooks.** LangGraph `Store` will create its own tables when initialized. No conflict with v1 tables.

---

## Future — Multi-Tenancy & Sharing

### Real auth (NextAuth)

**Why deferred.** Owner said "strictly solo, `user_id = 'me'` baked in" for v1.

**Trigger.** Owner is ready to invite a friend, share a hosted link, or sell access.

**Plan.** Drop in NextAuth with email passwordless. Replace every `user_id = 'me'` with the session's user id. Migrate the seeded `me` user to the owner's actual account at first login.

**Schema hooks (already present).**
- `users` table exists with `email` column
- All business tables have `owner_id` column
- API routes derive `user_id` from a single helper that returns `'me'` in v1 and the session user in v2

### Subscription / sharing model

**Why deferred.** Owner said "this is too early to think about, but I'm being open about my intention so that we can build something which doesn't need to be re-thought from the ground again."

**Trigger.** Auth is in place; ready to share or monetize agents.

**Plan.** Subscription tiers in `subscriptions.tier`. Billing webhook (Stripe / RevenueCat / Lemon Squeezy) inserts/updates rows. Agent-listing query already includes the subscription clause. Frontend agent grid grows a "Subscribed" tab.

**Schema hooks (already present).**
- `subscriptions` table exists, empty in v1
- `agent_configs.visibility` enum exists with `private | unlisted | public` values
- The agent-listing query already has the subscription join clause

### Pluggable secret backend

**Why deferred.** Env-var refs are sufficient for solo mode. Adding Vault / Doppler / SOPS in v1 would slow the initial build with no current threat.

**Trigger.** MCP server count grows past ~5 per agent (env-var sprawl); shared agents introduce auth-secret leakage risk; first non-owner subscriber.

**Plan.** Replace `auth_secret_ref` resolution from `os.environ[ref]` to a pluggable `SecretBackend.resolve(ref)` interface. Default impl reads env. Alt impls: Doppler SDK, SOPS-decrypted file, Vault transit. Configured via env var `SECRET_BACKEND={env|doppler|vault|sops}`.

**Schema hooks.** `auth_secret_ref` column already abstract enough — the format becomes backend-specific (e.g., `vault:secret/data/openai#api_key` instead of `OPENAI_API_KEY`).

### Cross-tenant secret isolation

**Why deferred.** Solo mode has no cross-tenant problem.

**Trigger.** First subscriber pays for access to an owner's agent that uses MCP servers with private auth.

**Plan.** Two paths: (a) shared agents are forbidden from using non-public MCP servers (simplest); (b) per-subscriber MCP credential overrides where the subscriber supplies their own auth at subscription time. (a) for the initial sharing rollout; (b) when needed.

---

## Future — Cloud Deploy

**Why deferred.** Owner said "local-only via Docker Compose" for v1.

**Trigger.** Want it accessible from outside home network, or sharing requires a public endpoint.

**Plan.** Containers are cloud-ready. Pick a target (Fly.io / Railway / DigitalOcean App Platform / Hetzner+Coolify), point its build at the existing `Dockerfile`s, swap local Postgres for managed (Neon / Supabase / RDS), set env vars in the platform. Add a `terraform/` or `pulumi/` directory if the deploy gets opinionated.

**Schema hooks.** None — connection strings are env vars.

---

## How to use this file

When the owner asks to add a feature, check this file first. If it's listed:

1. Acknowledge the deferred item explicitly: "This was deferred to vX.Y per `DEFERRED.md`. Re-evaluating now."
2. Confirm the trigger has been met (or the owner is overriding the trigger).
3. Follow the plan in this file as the starting point — it's already partially designed.
4. Update both `DEFERRED.md` (remove the item or mark "in progress") and the design changelog when done.

If the requested feature is **not** in this file but feels like it might overlap with a deferred item, surface the overlap and ask before proceeding.
