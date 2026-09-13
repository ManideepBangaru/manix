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
- **v1.2 (shipped)** — Activity Panel: `activity_log` channel + persisted subagent transcripts (capped 120 msgs / 4 KB each) + the frontend Activity Panel (`ActivityPanel.tsx` / `activityReducer.ts` / `useActivityStream.ts` — the older `ActivityTimeline.tsx` / `SubagentCard.tsx` split no longer exists). Entries below referencing "v1.2 ships persisted subagent transcripts" mean *this is already shipped*.
- **v1.5 (shipped)** — Sharper Orchestration: (a) `POST /agents/test` + inline Test panel, (b) user-configurable sub-sub-agents (`agent_sub_subagents` table + per-agent UI tab), (c) typed inter-stage data channel (`stage_outputs` reducer + `depends_on_stages` on `TaskSpecLLM` + server-side splicing in `fan_out`).
- **v1.6 (shipped\*)** — Ask-User HITL: builtin `ask_user(question, options[], allow_other, multi_select, rationale)` tool injected into every subagent (`agent_configs.ask_user_enabled DEFAULT TRUE`), `interrupt(...)`-based chip-card UI in chat (`AskUserCard.tsx`), Skip + Other support, hard cap of 3 distinct asks per dispatch, Test-panel preview via `GraphInterrupt` capture. See [ADR-0007](docs/adr/0007-ask-user-hitl-via-builtin-tool.md). **\*Correction (2026-07-17):** only the emit side + Test-panel preview shipped. **Resume through the real supervisor dispatch was never implemented** — `invoke_subagent` drove the subagent with a fresh task message and never threaded `Command(resume=...)` back into the paused `interrupt()`. Fixed by the interrupt bridge, [ADR-0012](docs/adr/0012-hitl-resume-through-imperative-dispatch.md) (v1.10).
- **v1.7 (shipped\*)** — Batched Ask-User: `ask_user(questions[1-3], rationale)` replaces the single-question schema; one `interrupt(...)` renders one card with stacked question groups, one Submit, position-matched `{answers: [...]}` resume. `ASK_USER_BATCH_CAP = 1` distinct batch per dispatch (total question budget ≤3 unchanged). Movie-recommender cold-start migrated to prose-titles-ask + one 3-question batch. See [ADR-0008](docs/adr/0008-ask-user-batched-asks.md). **\*Same correction as v1.6** — the batched schema shipped, but end-to-end resume only works as of [ADR-0012](docs/adr/0012-hitl-resume-through-imperative-dispatch.md).
- **v1.8 (shipped)** — DB-first configuration: the `models` table + encrypted API keys are the source of truth (Fernet, `HARNESS_ENCRYPTION_KEY`); `app_settings` holds general app config; `.env` is gone (boot-only secrets live in a setup.sh-generated `docker-compose.override.yml`); skills move DB-only (`skills.body` + `skill_assets`); `setup.sh` provisions the DB first then writes config via `python -m harness.setup_cli apply`. See [ADR-0009](docs/adr/0009-models-and-secrets-in-postgres.md), [ADR-0010](docs/adr/0010-zero-dotenv-db-first-setup.md), [ADR-0011](docs/adr/0011-skills-storage-db-only.md).
- **v1.9 (shipped)** — Frontend-driven model config (**Settings → Models & keys**; `setup.sh` no longer prompts for provider/model; the catalog is hard-enforced by `model_registry.is_enabled`) + memory extraction moved into the harness (`harness.memory_extract` via `model_registry`) so it runs on the user's default catalog model rather than being OpenAI-only. Amends [ADR-0006](docs/adr/0006-defer-step-5-and-trigger-extractor-per-turn.md).
- **v1.10 (shipped)** — HITL interrupt bridge: `ask_user` + tool-approval now pause the supervisor thread and resume the exact paused subagent (`sub:<name>:<call_id>`) end-to-end, for **single-subagent stages**. See [ADR-0012](docs/adr/0012-hitl-resume-through-imperative-dispatch.md). Parallel-stage HITL deferred (below).
- **v1.11 (shipped)** — Parallel-stage HITL: a subagent in a stage of >1 pauses and asks normally, siblings run to completion in the same superstep, and simultaneous asks queue and drain one card at a time keyed by LangGraph's `Interrupt.id`. See [ADR-0013](docs/adr/0013-parallel-stage-hitl.md).
- **v1.12 (shipped)** — Stability pass + chat experience. Capability half: **direct-to-agent mode** — a second graph (`agent`) bound per thread from the composer's route chip, supervisor fully bypassed ([ADR-0014](docs/adr/0014-direct-to-agent-mode.md)); nested sub-agent rows in the Activity Panel; liveliness across the HITL round-trip. Correctness half: fault isolation + deadlines on every dispatch, the harness checkpointer removed (the runtime provides it), two boot advisory locks, six security fixes ([ADR-0009](docs/adr/0009-models-and-secrets-in-postgres.md) amendment), a real extractor cursor table (memory-server migration 004), and one ask-user policy keyed on the router's `MISSING:` marker. Six ADRs amended — **read the blockquote at the top of an ADR before its body.**
- **Lock-config-per-thread (partially shipped)** — version snapshot + drift warning is live, and sub-resource mutations (skills / MCPs / builtin tools / sub-subagents) bump `agent_configs.version` via `_bump_agent_version_if_exists`. Full historical replay is still in this file (see v1.5 section below).

**Unnumbered since v1.10** (capability-neutral; see the `ARCHITECTURE.md` design changelog for the authoritative dated log): Ollama `num_ctx` default (2026-07-18), PWA + mobile-responsive layout, and OpenAI reasoning-model transport via the Responses API + non-streaming structured output (2026-08-27).

**Still deferred, reconfirmed 2026-09-13:** key rotation / envelope encryption, per-step subagent time travel, moving the client boundary for real RSC, and the `@langchain/react` migration. The four items deferred earlier in this pass — the Tailwind toolchain, the `md5(fact)` unique index, the legacy skills mount and syntax highlighting — were all **subsequently shipped** on 2026-09-13; each was blocked on a verification this environment could not perform, and in every case the fix was to change the approach so the check became possible rather than to ship unverified. See the struck entries below.

Anything below that does *not* contradict the above is still deferred.

---

## HITL — Human-in-the-loop

### ~~Parallel-stage HITL (interrupt-id-keyed resume + frontend queue)~~ — shipped v1.11 (2026-08-29)

**Shipped** by [ADR-0013](docs/adr/0013-parallel-stage-hitl.md). A subagent in a
parallel stage now pauses and asks normally; its siblings keep running to
completion in the same superstep. Several simultaneous asks queue and are
drained one card at a time, keyed by `Interrupt.id`.

The deferral rested on an assumption that proved false: probing a real
`StateGraph` showed LangGraph does **not** cancel siblings when one branch
interrupts, and a *partial* resume map leaves the others cleanly pending — so
its own `__interrupt__` list is the queue. The SDK already exposed
`interrupts` (plural) for exactly this. The fix was mostly deleting the guard.
Trigger, as predicted below, was a real workflow: thread
`01a04477-42c8-77a3-80dd-886e1e068dcb` lost the movie half of a two-part request.

The original entry is kept below for the record.

---

**Status.** ~~Deferred by [ADR-0012](docs/adr/0012-hitl-resume-through-imperative-dispatch.md).~~ Superseded by ADR-0013.

**Why deferred.** The v1.10 interrupt bridge makes `ask_user` / tool-approval
work end-to-end for **single-subagent stages**. When a stage fans out to >1
subagent and two of them `interrupt()` at once, the supervisor accumulates
multiple pending interrupts, and correct resume requires mapping each
`interrupt_id → decision` (LangGraph "handling multiple interrupts") plus a
frontend that renders/queues more than one card. That is a meaningfully larger
frontend + resume-routing change than the reported bug needed.

**Interim behaviour (shipped).** An interrupt fired inside a parallel stage
(`stage_size > 1`) makes the subagent stop with a graceful note
(`_PARALLEL_HITL_NOTE`) rather than pause, so the stage never dangles. A
`subagent.hitl_in_parallel_stage_skipped` warning is logged. (Auto-resuming the
paused subagent with a safe default was tried first but dropped — a nested
`Command(resume=...)` doesn't reliably resume a subagent mid-run, so it looped.)

**Trigger.** A real workflow where two specialists in the same parallel stage
both legitimately need to ask the user, or where auto-reject of a parallel
tool-approval is too blunt.

**Plan.** (1) Supervisor already surfaces `__interrupt__` as a tuple; keep each
`run_subagent` node calling its own `interrupt(payload)` (the bridge already
does this). (2) Tag each surfaced payload with its `call_id` so the frontend can
key answers. (3) Frontend: render an interrupt queue and submit
`command: { resume: { <interrupt_id>: decision, ... } }`. (4) Drop the
`stage_size > 1` auto-resolve guard in `invoke_subagent`.

**Schema hooks.** `checkpoint_ns = sub:<name>:<call_id>` already isolates each
subagent; `call_id` is already sealed deterministically into the plan.

---

## v1.5 — Routing & Discovery

### ~~Typed inter-stage data channel~~ — shipped 2026-05-21

**Status.** Shipped. `_SupervisorState` gains `stage_outputs: Annotated[dict[int, list[dict]], _merge_stage_outputs]`. `TaskSpecLLM` gains `depends_on_stages: list[int]`. `fan_out` splices upstream outputs into a dependent task at dispatch (`_splice_dependencies`, 8 KB per-stage cap, `[truncated]` marker on overflow). Stage outputs are filtered to the current plan's call_ids so prior-turn results don't leak into new-turn dispatches.

### ~~Live token streaming inside running subagent cards~~ — withdrawn

**Status.** Withdrawn by [ADR-0001](docs/adr/0001-subagent-panel-narrates-how-not-what.md). The direction was reversed: instead of plumbing live answer-tokens into the panel, subagent chat models are now tagged `nostream` so their tokens are explicitly omitted from `stream_mode="messages"`. The panel narrates the *how* (agents, stages, tool calls, timing), not the *what* (the answer). Reasoning-block streaming is the v1.5 replacement — see "Reasoning Stream" below.

### ~~Reasoning Stream — per-agent opt-in extended thinking~~ — shipped 2026-09-13

**Why deferred.** ADR-0001 makes the Activity Panel status-only by default. For subagents whose work is mostly model-internal (not many tool calls), the panel can feel quiet during long runs. Surfacing the model's *reasoning* (Anthropic extended-thinking blocks, OpenAI reasoning summaries — both exposed by LangChain as `content_blocks` of type `"reasoning"`) is the principled way to add liveness without re-introducing answer-text duplication. Deferred because (a) it requires per-agent opt-in (real schema + UI), (b) most subagent models don't support it, (c) it adds latency and token cost, and (d) the v1.0 fix doesn't need it.

**Trigger.** Any of: dogfooding shows the panel feels too quiet for non-tool-heavy subagents; users explicitly ask to see why an agent took 30s before answering; an agent's poor decisions can only be debugged by seeing its reasoning.

**Status.** Capture and rendering shipped 2026-09-13 per
[ADR-0015](docs/adr/0015-reasoning-in-the-activity-panel.md) (Accepted).
Migration `008` adds `reasoning_enabled` / `reasoning_budget` to
`agent_configs`, both **off by default**; `subagent_factory._apply_reasoning`
configures the built model; `_collect_reasoning` captures the blocks in
dispatch; `_dispatch_return` persists a `subagent_reasoning` activity_log
entry; the panel renders it collapsed.

**Agent-form UI shipped the same day.** A "Show reasoning" switch plus a
thinking-budget field, both gated on `providers[].supports_reasoning`, which the
`/providers` route derives from `subagent_factory.REASONING_PROVIDERS` — the
same set `_apply_reasoning` branches on, so the form cannot offer a toggle the
dispatch would ignore.

The plan below is kept for the record; it was superseded before implementation
(see the note under it).

**Plan — superseded by ADR-0015.** The original plan is kept below because its
technical core is still right, but two parts of it are not and ADR-0015 amends
them: it was **live-only** (custom events, which die with the browser session —
the exact failure the `ask_user` Q&A work just hit), and it treated `nostream`
as a sequencing detail rather than an open question about whether reasoning
blocks survive that filter at all. ADR-0015 stores reasoning as a capped
`activity_log` entry instead, and gates implementation on a spike of the
`nostream` question.

> ~~Add `reasoning_enabled bool` and `reasoning_budget int?` columns to `agent_configs`. In `subagent_factory.py`, when `reasoning_enabled`, configure the model with provider-appropriate flags (e.g. `thinking={"type": "enabled", "budget_tokens": reasoning_budget}` for Anthropic) **before** applying the `nostream` tag. Extend `_emit_message_chunk` in `subagent_dispatch.py` to detect `content_blocks` of type `"reasoning"` on streamed chunks and emit a new `subagent_reasoning_chunk` event (call_id, delta, node) via the custom-event channel. Frontend reducer adds a `reasoningPreview: string` field to `SubagentRow`; `ActivityPanel` renders it inside the existing per-row container under the tool chips, with natural-growth cap matching the previously-defined ~360px rule (re-introduce the rule in CONTEXT.md when this ships). Agent-form UI gets a toggle + budget slider gated by provider capability detection.~~

**Confirmed since.** LangChain does normalise Anthropic `thinking` blocks and
OpenAI `reasoning` summaries into a standard `content_blocks` entry of type
`"reasoning"`, streamable via `stream_mode="messages"` — so the capture surface
in the original plan is real.

**Schema hooks.** Additive columns on `agent_configs` only, plus one additive
`activity_log` event kind. ADR-0001 enforces that this is the *only* sanctioned
path back to streaming text in the panel.

### Semantic-search-then-delegate routing

**Why deferred.** With ≤10 subagents, the supervisor's tool list is small enough that a mini-class model routes accurately. Building semantic search is non-trivial (embeddings, vector store, retrieval evaluation) and would inflate v1 scope without a current pain point.

**Trigger.** Any of: subagent count > 10–15; supervisor latency feels slow on simple queries; observed routing accuracy in LangSmith eval drops below ~85%; system prompt token count climbs past ~3k.

**Plan.** Replace the auto-generated `transfer_to_*` tool list with two tools on the supervisor:
- `find_agent(query: str) -> list[AgentSummary]` — embeds the query, vector-searches against agent descriptions, returns top-3 with name + description + match score
- `transfer_to_agent(agent_id: str, task: str)` — invokes the named subagent

Supervisor prompt is updated to "always call `find_agent` first if you're unsure which agent to use."

**Schema hooks (already present).** None needed; this is a runtime change. We may add an `agent_configs.embedding vector(1536)` column when this lands. Postgres `pgvector` extension would be enabled then.

### ~~`@agent-name` mention syntax for direct addressing~~ — superseded 2026-09-13

**Status.** Superseded by [ADR-0014](docs/adr/0014-direct-to-agent-mode.md), which ships direct
addressing as a per-*thread* binding (a second graph + a real composer picker) rather than a
per-*message* mention. Per-message addressing was rejected because it lets one thread interleave
routed and direct turns, which makes "what is this thread" unanswerable and the checkpoint
namespaces inconsistent.

**Why it was deferred.** Always-supervisor routing covers the common case. Direct addressing is an escape hatch for when the supervisor is wrong, and we don't yet know how often that happens.

**Trigger.** User reports frustration with supervisor's choices, or LangSmith eval shows >10% routing errors.

**Plan.** Frontend chat input parses `@agent-name <message>` and adds a `force_agent` field to the run config. The supervisor's first node checks for `force_agent` and bypasses LLM routing entirely, calling the named agent directly.

**Schema hooks.** None.

---

## v1.5 — Subagent Configuration

### ~~User-configurable sub-sub-agents~~ — shipped 2026-05-21

**Status.** Shipped. New `agent_sub_subagents` table (PK `(agent_id, name)`, tools stored as JSONB list of builtin REGISTRY names, ON DELETE CASCADE to parent). CRUD endpoints under `/agents/{id}/sub-subagents` (POST/PATCH/DELETE bump parent's `agent_configs.version` and call `invalidate_subagent`, consistent with how `agent_skills`/`agent_mcp_servers` mutations behave). Frontend gets a `"sub-agents"` tab and a `SubSubagents.tsx` editor. Tool picker is scoped to builtin tools only for v1.5; MCP/skill scoping deferred until a real use case lands.

### ~~Inline "Test" panel in agent-config form~~ — shipped 2026-05-21

**Status.** Shipped. `POST /agents/test` accepts a full unsaved config (+ optional `agent_id` to layer in saved skills/MCPs/builtins/sub-sub-agents) and one `message`, builds the deepagent transiently via `subagent_factory.build_transient` (no cache, no DB write, `require_tool_approval=False`), returns `{content, elapsed_ms}`. UI: collapsible panel at the bottom of `AgentForm` reading current form state. 60-second wall-clock timeout; `init_chat_model` ValueErrors mapped to 400.

---

## v1.5 — Lock-config-per-thread strict enforcement

**Why deferred.** The v1.0 docs claim threads snapshot `agent_config_version` at first message and replay through that exact version forever. The v1 implementation snapshots into thread metadata for audit and warns on drift, but does **not** actually load the historical config — it always falls back to the current version because there is no `agent_config_versions` history table. So today the guarantee is "we know when drift happens" not "drift is impossible."

**Trigger.** Any of: a real incident where a mid-thread agent edit changed past behavior in a way the user noticed; we begin charging or sharing agents (where reproducibility matters legally); the `agent.version_drift` warning fires in production logs more than occasionally.

**Plan.**
1. Add `agent_config_versions` table — same columns as `agent_configs` plus `(agent_id, version)` PK; on every PATCH to `agent_configs`, INSERT the *previous* row before bumping version.
2. Mirror for the satellites that affect agent behavior: `agent_skills_versions`, `agent_mcp_servers_versions`, `agent_builtin_tools_versions`. Each keyed by `(agent_id, agent_version, …)`.
3. Refactor `subagent_factory._load_agent_full(agent_id)` (`subagent_factory.py:127`) → `_load_agent_full(agent_id, version)` reading from the versioned tables when `version != current`.
4. Cache key becomes `(agent_id, version)` — already is. Just plumb `snapshot_version` (computed in `subagent_dispatch.invoke_subagent`, ~line 197) through to the load side, where it is currently ignored.

**Schema hooks (already present).** `agent_configs.version` is bumped on every PATCH *and* on sub-resource attach/detach (`control_plane/agents.py::_bump_agent_version_if_exists`); `subagent_dispatch._ensure_version_snapshot` (line 69) already writes the snapshot to thread metadata, and `snapshot_version` already rides into the dispatch's log fields, LangSmith tags, and metadata.

---

## v1.7 — Ask-User follow-ups

### ~~Question history in the Activity Panel's subagent row~~ — shipped 2026-09-13

**Status.** Shipped. The trigger fired exactly as written — the owner asked to
scroll back and see what a specialist asked and what they picked.

**The original plan was wrong and was not followed.** It said *"Backend already
persists everything needed (the tool call args carry the question + options;
the tool result carries the rendered selection string)"* and *"Schema hooks:
None — purely a frontend projection"*. That was true when written at v1.6, and
[ADR-0001](docs/adr/0001-subagent-panel-narrates-how-not-what.md)'s transcript
slimming made it untrue: `_project_message` drops message content (so the
result string, and with it the answers, is gone) and `_cap_args` truncates tool
args to 200 characters, which an `ask_user` payload always exceeds (so the
questions are a truncated JSON string). A frontend-only attempt following this
plan shipped an ask with zero questions, rendered as an empty bordered box, and
was reverted.

**What shipped instead.** A durable `subagent_asked_user` entry in
`activity_log`, written once per batch by `_dispatch_return` with the questions
**and** answers together — the `ActivityEventAskedUser` TypedDict already
existed in `models.py` for the live event and now documents both writers.
`invoke_subagent` collects each resolved exchange at the HITL bridge
(`_record_ask`, gated on `type == "ask_user"` so tool approvals are excluded,
deduped on `request_id` because the node re-runs per resume leg). The frontend
reducer creates `SubagentRow.asks` from the durable entry and dedupes the live
overlay against it.

**Schema hooks.** None — `activity_log` is an append-only state channel with an
existing event vocabulary. No migration.

### LangSmith eval for ask cadence

**Why deferred.** The hard cap (`ASK_USER_HARD_CAP = 3`) is the floor; the instruction block is the soft preference. We don't yet measure how often the cap fires, or how often agents ask when they shouldn't have. v1.6 ships without instrumentation beyond `log.warning("ask_user.hard_cap_reached", ...)`.

**Trigger.** Any of: cap-reached warnings show up in logs more than occasionally; users complain that an agent asks instead of answering; we want to A/B the instruction block wording.

**Plan.** Dataset of `(user_message, expected_action)` pairs labelled "should_ask" / "should_answer". Run agents over the dataset via the test harness; emit `ask_user` invocations as trace events; LangSmith trajectory eval scores whether the agent did the right thing.

**Schema hooks.** None — leverages existing LangSmith per-agent project tagging.

### Multi-turn Ask flow in Test panel

**Why deferred.** v1.6's `POST /agents/test` is one-shot — it captures the first `GraphInterrupt` and returns the payload as a preview. There's no resume; users can't iterate a multi-question flow inside the test panel.

**Trigger.** Users want to validate that their system prompt produces the *right* second question after a particular first answer.

**Plan.** Promote `POST /agents/test` to a stateful endpoint (or add `POST /agents/test/resume`) that carries a `thread_id` across the interrupt boundary. Test panel UI gains an inline `AskUserCard` (not in `preview` mode) that resumes the run.

**Schema hooks.** None — would reuse the LangGraph SDK's thread/run surface.

---

## v1.5 — HITL via LangChain `HumanInTheLoopMiddleware`

**Why deferred.** LangChain v1 (released 2026-04-20) ships a built-in `HumanInTheLoopMiddleware` that interrupts on configured tool calls and supports approve / reject / edit-args decisions natively. This overlaps with the custom per-tool HITL wrapper currently in `subagent_factory.py`, plus the supervisor-level interrupt bridge in `subagent_dispatch.py` that surfaces and resumes it (ADR-0012). The wrapper works, its interrupt payload (`{type, agent, tool, args, rationale}`) is wired into `frontend/components/chat/HitlApprovalCard.tsx`, and swapping it out now would require either reshaping the frontend payload or writing a translation layer — both bigger than the win. We migrated to `create_agent` for the import + `system_prompt` rename only; the middleware swap is a separate refactor.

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

### ~~Real persistence / semantic memory layer~~ — superseded 2026-05-21

**Status.** Rebuilt as a standalone MCP server (`apps/memory-server/`), not an embedded LangGraph `Store`. See [ADR-0001](docs/adr/0001-memory-as-standalone-mcp-server.md) and [docs/plans/memory-architecture-plan.md](docs/plans/memory-architecture-plan.md). Steps 1–4 shipped; Step 6 in progress; Step 5 (document feedback UI) deferred — see entry below.

### ~~Unique index on `(owner, scope, agent_id, memory_type, md5(fact))`~~ — shipped 2026-09-13

**Status.** Done, as `apps/memory-server/migrations/005_unique_current_fact.sql`, and **partial** on
`superseded_by IS NULL` as the deferral note insisted — a full-history constraint would silently
drop a re-asserted preference.

**How the destructive-dedup risk was removed rather than accepted.** The blocker was that making
room for the index meant deleting duplicate rows, unverifiable here and unrecoverable if wrong —
and `superseded_by`'s `ON DELETE SET NULL` would have quietly promoted superseded rows back to
current truth. The migration deletes nothing: duplicates are marked superseded by their own
survivor (highest confidence, then newest, matching `recall_facts`' ordering), which is the table's
existing mechanism. They leave the partial index's predicate on their own, the audit trail keeps
every row, and there is no FK to break.

`write_extraction` and `insert_fact` gained `ON CONFLICT … DO NOTHING`, resolving a restated fact to
the existing current row so `supersedes` indices still line up — with a guard against the resulting
`winner == loser` case, which would have set `superseded_by = id` and dropped the row out of
current truth entirely.


### `forget` / preference-reset tool on memory-server

**Why deferred.** "Reset my preferences" surfaced as a real user request
(2026-07-02 dogfooding), but the memory-server tool surface has no deletion
primitive — only `recall_*`, `record_document_interaction`,
`update_document_feedback`, `extract_now`. The existing
**supersede-on-conflict** machinery already gives recalibration workable
semantics for free: fresh answers recorded via post-turn extraction outrank
contradicting old facts, and default reads filter superseded rows. The
movie skill now leans on that (calibration fires on explicit recalibration
requests and tells the user new preferences take precedence). True deletion
adds design weight — bulk vs. per-fact scope, Tier-3 document interactions
vs. Tier-2 facts, tombstones vs. hard delete, and how embeddings of
"forgotten" recommendations should affect `recall_similar_documents`.

**Trigger.** Supersede proves insufficient in practice: a user wants facts
*gone* rather than outranked (privacy-shaped requests, "forget my old
profile entirely"), or stale superseded facts measurably pollute
similarity recall, or recalibration flows leave contradictory fact pairs
that confuse extraction confidence.

**Plan.** Add `forget_facts(scope, agent_id?, fact_ids? | all: bool)` to
memory-server: soft-delete via a `deleted_at` column (tombstone — keeps
audit trail, excluded from every read path including similarity search).
Optionally `forget_documents(agent_id, before?)` for Tier-3. The movie
skill's recalibration path then calls it when the user says "reset", before
running the calibration batch. Owner-scoped via bearer token like every
other tool; never callable cross-tenant.

**Schema hooks.** None yet — `deleted_at` columns are additive when this
lands.

### Step 5 — Document feedback UI in the harness

**Why deferred.** Bundles four sub-deliverables (file upload, chat-side document summarisation, like/dislike/neutral chip wiring with a control-plane route per ADR-0002, and next-turn retrieval) that are all frontend-shaped. None of them block Step 6 (background extractor), and the memory-server tool surface that this step would have driven (`record_document_interaction`, `update_document_feedback`, `recall_recent_documents`, `recall_similar_documents`) is already reachable from Claude Desktop / Inspector / any MCP client. See [ADR-0006](docs/adr/0006-defer-step-5-and-trigger-extractor-per-turn.md).

**Trigger.** A documented need for in-chat document analysis surfaces, OR the owner wants to share a document with an agent and have its feedback shape future recommendations.

**Plan.** [docs/plans/memory-architecture-plan.md §5 Step 5](docs/plans/memory-architecture-plan.md) — the sub-task list is intact; the deferral only suspends *the harness UI work*, not the server-side surface.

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

**Why deferred.** As of v1.8 ([ADR-0009](docs/adr/0009-models-and-secrets-in-postgres.md)) secrets are Fernet-encrypted in Postgres (`models.api_key_encrypted`, `agent_mcp_servers.auth_token_encrypted`), keyed by `HARNESS_ENCRYPTION_KEY`. That's sufficient for solo mode. A managed backend (Vault / Doppler / SOPS) would slow the build with no current threat.

**Trigger.** Shared agents introduce auth-secret leakage risk; first non-owner subscriber; compliance requires a managed KMS.

**Plan.** Introduce a `SecretBackend.resolve(ref)` seam in `harness.crypto` / `harness.model_registry`. Default impl decrypts the DB column with the local Fernet key. Alt impls: AWS KMS / Vault transit (the DB stores a ciphertext blob the backend decrypts) or a manager ref (Doppler/SOPS) the DB stores instead of a token.

**Schema hooks.** `api_key_encrypted` / `auth_token_encrypted` are opaque strings — a backend can reinterpret them (e.g. `vault:transit/keys/openai#<ciphertext>`) with no migration.

### Encryption-key rotation & envelope encryption

**Why deferred.** v1.8 uses a single symmetric Fernet key (`HARNESS_ENCRYPTION_KEY`) for all secrets, generated once by `setup.sh`. Rotating it means re-encrypting every `models.api_key_encrypted` / `agent_mcp_servers.auth_token_encrypted` / encrypted `app_settings` row under the new key — there is no rotation path today. Fine for solo local use.

**Trigger.** The key is suspected leaked; a shared/hosted deployment needs periodic rotation; compliance mandates envelope encryption (per-secret data keys wrapped by a KMS master key).

**Plan.** Add `python -m harness.setup_cli rotate-key` that takes old+new keys, decrypts-then-re-encrypts every secret column in one transaction, then swaps `HARNESS_ENCRYPTION_KEY` in the override. For envelope encryption, store a wrapped data key per row and unwrap via KMS — pairs with the pluggable-secret-backend entry above.

**Schema hooks.** None — the encrypted columns already hold opaque tokens.

### Cross-tenant secret isolation

**Why deferred.** Solo mode has no cross-tenant problem.

**Trigger.** First subscriber pays for access to an owner's agent that uses MCP servers with private auth.

**Plan.** Two paths: (a) shared agents are forbidden from using non-public MCP servers (simplest); (b) per-subscriber MCP credential overrides where the subscriber supplies their own auth at subscription time. (a) for the initial sharing rollout; (b) when needed. Note: MCP tokens are now encrypted per-agent (`agent_mcp_servers.auth_token_encrypted`, ADR-0009), so a shared agent would expose the owner's token to subscribers at runtime — (a) or (b) is required before any sharing.

---

## v1.8 — DB-first configuration follow-ups

### Binary skill assets

**Why deferred.** `skill_assets.content` is `TEXT` (ADR-0011), matching the deepagent virtual filesystem, which is text-only. Binary assets (images, PDFs, zipped scaffolds) would need `BYTEA` + base64 in the API and a VFS that can carry bytes — scope creep with no current consumer.

**Trigger.** A skill needs to ship a real binary asset, or deepagents gains binary VFS support.

**Plan.** Add a `skill_assets.content_bytes BYTEA` column (or a `is_binary` flag + base64 in `content`), teach `build_skill_bundle` / the Monaco editor to round-trip base64, and gate on VFS binary support.

**Schema hooks.** `skill_assets` is additive — a `BYTEA` column drops in cleanly.

### ~~Remove the transitional legacy-skills mount~~ — shipped 2026-09-13

**Status.** Done. The mount, `HARNESS_SKILLS_ROOT`, `harness.skill_import` (and its every-boot
lifespan call), `backend/data/` and the now-caller-less `skill_loader.parse_frontmatter` are all
gone.

**How the blocked precondition was cleared.** The trigger — "the first successful boot on migration
005 has run everywhere" — was unverifiable by whoever did the removal, because the answer lives in a
database they may not have. So the backfill moved into the database instead:
`backend/migrations/007_skill_body_backfill.sql` inlines the three `SKILL.md` bodies as
dollar-quoted literals and applies them `WHERE body = ''` — 005's default and the exact condition
the boot importer used. Idempotent, recorded by the migration runner, and a no-op on any install
already backfilled or on a fresh one where those ids don't exist.


### Randomized Postgres credentials

**Why deferred.** The base `docker-compose.yml` uses static `harness/harness` Postgres creds (local-only v1). Fine behind localhost; a hosted deploy should not ship default creds.

**Trigger.** Any non-localhost Postgres exposure.

**Plan.** Have `setup.sh` generate a random `POSTGRES_PASSWORD` into the override and thread it through `DATABASE_URI` / `DATABASE_URL` / `MEMORY_DATABASE_URL`. One-line-per-service override change.

**Schema hooks.** None — all connection strings are already env-driven.

---

## Frontend — toolchain

### ~~Removing the Tailwind toolchain~~ — shipped 2026-09-13

**Status.** Done. `tailwindcss`, `autoprefixer` and `postcss` are out of `package.json`;
`tailwind.config.ts` and `postcss.config.mjs` are deleted. Deleting the postcss config restores
Next's own built-in PostCSS pipeline, which includes autoprefixer — so prefixing is not lost.

**How the unverifiable part was made verifiable.** The deferral note was right that Preflight is
load-bearing and that no screenshot was available here. A screenshot was the wrong instrument
anyway: `svg { display: block }` shifts alignment by a couple of pixels in dozens of places, which
is exactly what eyes miss. Instead Preflight is **vendored verbatim** into the top of
`globals.css`, with its four `theme()` calls resolved against the config being deleted, so the
computed styles are identical by construction rather than by inspection.

Verified by diffing the **compiled** CSS before and after: 528 rules → 480, **zero selectors added**,
no `.rf-*` rule lost, and no Preflight declaration lost except the two deliberately-dropped
`--tw-content` lines (read only by Tailwind's `content-*` utilities, which no longer exist). The 48
removed selectors are all unused Tailwind utilities — confirmed against every `className` string in
the app; the only collision, `grow`, is covered by globals' own more-specific
`.rf-palette-foot .grow`. The 40 changed rules are autoprefixer target differences in both
directions (`grid-gap` and `-webkit-sticky` gained, `-moz-placeholder`/`-moz-selection` dropped).


### ~~Skills storage → object storage / shared volume~~ — superseded 2026-07-16

**Status.** Superseded by [ADR-0011](docs/adr/0011-skills-storage-db-only.md).
Skills now live in Postgres (`skills.body` + `skill_assets`), not the local
filesystem — so the multi-replica / ephemeral-filesystem problem this entry
described is solved by the DB (shared, transactional, backed up). The
`folder_path` column and the volume mount are gone. Object storage is no
longer needed; if skills ever grow large binary assets, see "Binary skill
assets" below.

### Cross-replica cache invalidation (supervisor + subagent memoization)

**Why deferred.** `build_supervisor` (per-user, 60s TTL) and `build_subagent`
(per `(agent_id, version)`, 300s TTL) memoize in process memory, and agent
CRUD calls `invalidate_supervisor` / `invalidate_subagent` in-process. With
one replica, invalidation is exact. With N replicas, an agent edit only
invalidates the replica that served the PATCH; the others serve the stale
build until TTL expiry. The subagent cache mostly self-heals (it's keyed by
version, and dispatch reads the current version from the DB), but the
supervisor's registry of agents can lag up to its TTL.

**Trigger.** Second backend replica. Until then this is a non-issue.

**Plan.** Either (a) accept TTL-bounded staleness and shorten the supervisor
TTL, documented as an SLO ("agent edits propagate within 60s"), or (b) add a
Postgres LISTEN/NOTIFY (already in the stack — no Redis needed per ADR-0004)
channel `cache_bust` that every replica subscribes to; agent/skill mutations
NOTIFY with `{kind, user_id, agent_id}` and each replica evicts locally.
(b) is ~50 lines and keeps exactness; pick it if (a)'s SLO ever bites.

**Schema hooks.** None.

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
