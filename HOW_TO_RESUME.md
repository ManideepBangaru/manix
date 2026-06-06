# How to Resume Working on Manix

This is the runbook for coming back to this project after time away. It is **not** the original "I just finished design, how do I start implementing" handoff — that handoff is done. The codebase is real and the design has moved on from v1.0.

For the **previous** version of this doc (the pre-implementation handoff that walked you through dropping `CLAUDE.md` / `ARCHITECTURE.md` / `DEFERRED.md` into a fresh repo and bootstrapping Claude Code from scratch), see git history: `git log --diff-filter=D -- HOW_TO_RESUME.md` and the commit that introduced it.

---

## TL;DR

1. **Read the headers, not the whole books.** `README.md` "Current status / next phase" is the snapshot. `ARCHITECTURE.md`'s **Design changelog** at the bottom is the diff log. `DEFERRED.md` is the to-do.
2. **Spin it up.** `cp .env.example .env`, fill `LANGSMITH_API_KEY` + `ANTHROPIC_API_KEY` + `OPENAI_API_KEY` (the last is for the memory-server's embeddings + extraction), then `docker compose up --build`. Frontend on :3000, backend on :2024, memory-server on :8765.
3. **Pick a next-phase item** from `README.md` → "Next phase" or `DEFERRED.md`. Each deferred item has a `Plan` section with concrete starting steps and schema hooks.
4. **Follow the architectural workflow** — see `CLAUDE.md` "Architectural workflow expectations". Classify the change as **tweak / refactor / rebuild** before implementing, and append to `ARCHITECTURE.md`'s Design changelog when done.

---

## What's actually built (harness v1.7 + memory Steps 1/2/6)

| Layer | State |
|---|---|
| Backend orchestration | Router-Plan-Dispatch supervisor (LangGraph `StateGraph`: `router → chitchat \| (stage_runner → run_subagent ×N → collect_stage)* → emit_final`). Parallel fan-out via `Send` edges; typed inter-stage channel (`stage_outputs` + `depends_on_stages`, server-side splicing). |
| Subagent runtime | `create_deep_agent` per agent config. Direct dispatch via `invoke_subagent` (no `transfer_to_*` tool indirection). Each run isolated under `checkpoint_ns=sub:<name>:<call_id>`. Sub-sub-agents: `research-agent` + `summarizer` defaults, plus user-configured (`agent_sub_subagents`). |
| Activity log | `activity_log` channel on `SupervisorState`. Events: `router_decided`, `stage_started`, `subagent_started/finished` (transcript capped 120 msgs / 4 KB each), `subagent_asked_user`, `final_emitted`, `chitchat_replied`. |
| Frontend chat | `ActivityPanel.tsx` (per-turn narrator, fed by `activityReducer.ts` + `useActivityStream.ts`) renders subagent rows + tool chips under each assistant turn. Narrates the *how*, never the *what* (ADR-0009). |
| HITL — tool approval | Custom per-tool wrapper in `subagent_factory.py` (`interrupt({type:"tool_approval", …})`). Frontend `HitlApprovalCard.tsx`. Approve / reject / edit-args. |
| HITL — Ask-User | Builtin `ask_user` tool on every subagent (`tools/ask_user.py`); batched 1–3 chip-shaped questions per call (ADR-0007/0008). Frontend `AskUserCard.tsx`. |
| Long-term memory | Standalone memory MCP server (`apps/memory-server/`, `:8765`). Harness `memory_client.py` recalls a profile block into chitchat + fires `extract_now` fire-and-forget post-turn. Tier 2 facts + Tier 3 doc interactions in a separate `memory` db. |
| Time travel | `useStream({ fetchStateHistory: {limit: 200} })`. Edit-a-user-message forks from `firstSeenState.parent_checkpoint`. Supervisor-message-boundary granularity only. `ConfigDriftBanner.tsx` warns on snapshotted-vs-current config drift. |
| Lock-config-per-thread | Partially shipped: thread snapshots `agent_config_version` at first dispatch and logs a drift warning. Historical replay table (full strict enforcement) is still in `DEFERRED.md`. |
| Control plane | Starlette routes mounted via `langgraph.json#http`: `/agents` (+`/test`, `/{id}/sub-subagents`), `/skills`, `/threads`, `/settings`, `/providers`, `/tools/builtin`. |
| Persistence | `AsyncPostgresSaver` shared by supervisor + every subagent (`harness` db). Memory-server owns the `memory` db. Migrations under `backend/migrations/` + `apps/memory-server/migrations/`. |
| Observability | LangSmith wired from day one (`LANGSMITH_TRACING=true`), structlog JSON logs. |
| Deploy | Docker Compose: `postgres` (pgvector/pg16) + `redis` + `backend` (LangGraph production runtime) + `memory-server` + `frontend`. |

---

## What's next (the backlog)

The v1.5 backlog (typed inter-stage channel, user-configurable sub-sub-agents, inline Test panel) **has shipped**, as have Ask-User HITL (v1.6/v1.7) and the memory server (Steps 1/2/6). Pulled from `DEFERRED.md` — full reasoning, triggers, plans, and schema hooks live there.

| Item | Why it's next | Starting point |
|---|---|---|
| Reasoning Stream | ADR-0009 made the Activity Panel status-only; non-tool-heavy subagents feel quiet. Surfacing model reasoning blocks is the sanctioned way to add liveness. | `reasoning_enabled`/`reasoning_budget` cols on `agent_configs`; emit a `subagent_reasoning_chunk` custom event; render under tool chips in `ActivityPanel`. |
| Semantic-search routing | Naive list-all registry breaks once subagent count > ~10. | `find_agent(query) → top-3` + `transfer_to_agent(id, task)` tools on the supervisor; `pgvector` + `agent_configs.embedding`. |
| `@agent-name` direct addressing | Escape hatch when the router routes wrong. | Frontend parses `@name`; passes `force_agent` in run config; router bypasses LLM if set. |
| Strict lock-config-per-thread | Snapshot + warn is shipped; replay is not. | `agent_config_versions` history table; refactor `_load_agent_full(agent_id)` → `(agent_id, version)`. |
| HITL via `HumanInTheLoopMiddleware` | LangChain v1 ships this natively now. | Swap custom wrapper for `middleware=[HumanInTheLoopMiddleware(interrupt_on=…)]`; map `HITLRequest` → existing frontend payload. |
| Memory Step 5 — document feedback UI | Tier-3 tools exist server-side; the in-chat upload + like/dislike-chip UI is parked (ADR-0006). | `docs/plans/memory-architecture-plan.md §5 Step 5`; wire `record_document_interaction` / `update_document_feedback` from the chat surface. |

Beyond this (v2 / future): per-step subagent drill-down for time travel, NextAuth + subscriptions, pluggable secret backend, cloud deploy. See `DEFERRED.md`.

---

## Where to look in the code

```
backend/src/harness/
  supervisor.py            # the graph — router_node, stage_runner_node, run_subagent_node, emit_final_node; memory recall + post-turn extract scheduling
  router_prompt.py         # the PlanLLM-shaped routing prompt (+ preference-refinement routing rule)
  subagent_dispatch.py     # invoke_subagent() — checkpoint_ns isolation, transcript capture, version snapshot
  subagent_factory.py      # build_subagent()/build_transient() — create_deep_agent + per-tool HITL wrapper + ask_user injection
  memory_client.py         # MCP client → memory-server: get_user_profile_block + trigger_extract
  skill_loader.py          # SKILL.md folder reader + always/discoverable load modes
  control_plane/           # Starlette routes for /agents (+/test, sub-subagents) /skills /threads /settings
  bootstrap.py             # lifespan: migrations, PostgresSaver.setup, app wiring
  tools/                   # builtin catalog + ask_user + default sub-sub-agents (research-agent, summarizer)

apps/memory-server/src/memory_server/
  server.py tools.py resources.py   # FastMCP server + MCP tools/resource (recall_user_facts, extract_now, …)
  storage/{semantic,episodic}.py    # Tier 2 facts + Tier 3 doc interactions
  extractor/{runner,llm,prompts}.py # in-process per-turn fact extractor

frontend/components/chat/
  Chat.tsx                 # useStream wiring, branching, edit-to-fork, interrupt dispatch
  ActivityPanel.tsx        # per-turn narrator (subagent rows + tool chips); narrates how, not what
  activityReducer.ts       # activity_log + custom events → per-turn timeline map
  useActivityStream.ts     # binds live custom events into the timeline
  HitlApprovalCard.tsx     # approve / reject / edit-args UI for tool_approval interrupts
  AskUserCard.tsx          # batched chip-card for ask_user interrupts (ADR-0007/0008)
  ConfigDriftBanner.tsx    # warns when thread's snapshotted agent config has drifted
  MessageBubble.tsx
  Composer.tsx
```

---

## If you change the design

Follow the workflow in `CLAUDE.md` → "Architectural workflow expectations":

- **Tweak** (≤2 components, no schema change): apply, append a one-line entry to the **Design changelog** at the bottom of `ARCHITECTURE.md`.
- **Refactor** (3–5 components, additive schema change): pause, plan with What/Why/How + Mermaid, get sign-off, update affected sections of `ARCHITECTURE.md` and the changelog.
- **Rebuild** (architectural style flip or non-additive schema change): explicit "this is a rebuild" call, restart from design phase, archive the old version.

When implementing a deferred item, also update `DEFERRED.md` (remove the item or mark it "in progress / shipped in vX.Y").
