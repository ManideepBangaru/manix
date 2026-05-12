# How to Resume Working on Manix

This is the runbook for coming back to this project after time away. It is **not** the original "I just finished design, how do I start implementing" handoff — that handoff is done. The codebase is real and the design has moved on from v1.0.

For the **previous** version of this doc (the pre-implementation handoff that walked you through dropping `CLAUDE.md` / `ARCHITECTURE.md` / `DEFERRED.md` into a fresh repo and bootstrapping Claude Code from scratch), see git history: `git log --diff-filter=D -- HOW_TO_RESUME.md` and the commit that introduced it.

---

## TL;DR

1. **Read the headers, not the whole books.** `README.md` "Current status / next phase" is the snapshot. `ARCHITECTURE.md`'s **Design changelog** at the bottom is the diff log. `DEFERRED.md` is the to-do.
2. **Spin it up.** `cp .env.example .env`, fill `LANGSMITH_API_KEY` + `ANTHROPIC_API_KEY`, then `docker compose up --build`. Frontend on :3000, backend on :2024.
3. **Pick a next-phase item** from `README.md` → "Next phase (v1.5)" or `DEFERRED.md`. Each deferred item has a `Plan` section with concrete starting steps and schema hooks.
4. **Follow the architectural workflow** — see `CLAUDE.md` "Architectural workflow expectations". Classify the change as **tweak / refactor / rebuild** before implementing, and append to `ARCHITECTURE.md`'s Design changelog when done.

---

## What's actually built (as of `build-v0.3`)

| Layer | State |
|---|---|
| Backend orchestration | Router-Plan-Dispatch supervisor (6-node LangGraph: `router → chitchat \| (stage_runner → run_subagent ×N → collect_stage)* → emit_final`). Parallel fan-out via `Send` edges. |
| Subagent runtime | `create_deep_agent` per agent config. Direct dispatch via `invoke_subagent` (no `transfer_to_*` tool indirection). Each run isolated under `checkpoint_ns=sub:<name>:<call_id>`. |
| Activity log | `activity_log` channel on `SupervisorState`. Events: `router_decided`, `stage_started`, `subagent_started/finished` (transcript capped 120 msgs / 4 KB each), `final_emitted`, `chitchat_replied`. |
| Frontend chat | `ActivityTimeline.tsx` + `SubagentCard.tsx` render the timeline under each assistant turn. Live in-progress shimmer, expandable transcripts with tool calls visible. |
| HITL | Custom per-tool wrapper in `subagent_factory.py` (`interrupt({type:"tool_approval", …})`). Frontend `HitlApprovalCard.tsx` reads the payload directly. Approve / reject / edit-args. |
| Time travel | `useStream({ fetchStateHistory: {limit: 200} })`. Edit-a-user-message forks from `firstSeenState.parent_checkpoint`. Supervisor-message-boundary granularity only. |
| Lock-config-per-thread | Partially shipped: thread snapshots `agent_config_version` at first dispatch and logs a drift warning. Historical replay table (full strict enforcement) is still in `DEFERRED.md`. |
| Control plane | Starlette routes mounted via `langgraph.json#http`: `/agents`, `/skills`, `/mcps`, `/threads`, `/settings`, `/providers`. |
| Persistence | `AsyncPostgresSaver` shared by supervisor + every subagent. Migrations under `backend/migrations/`. |
| Observability | LangSmith wired from day one (`LANGSMITH_TRACING=true`), structlog JSON logs. |
| Deploy | Docker Compose (Postgres 16 + Redis 7 + LangGraph production runtime image + frontend). |

---

## What's next (the v1.5 backlog)

Pulled from `DEFERRED.md` — full reasoning, triggers, plans, and schema hooks live there.

| Item | Why it's next | Starting point |
|---|---|---|
| Typed inter-stage data channel | Stage B currently gets the *expected* output shape, not stage A's real reply. Brittle past 2 stages. | Add `stage_outputs: dict[int, list[SubResult]]` slot on `SupervisorState`; `stage_runner` renders A's content into B's task before dispatch. |
| Live token streaming in running cards | Today the transcript only appears post-finish. >10s subagent runs feel opaque. | `streamMode: ["values", "messages-tuple"]` + `subgraphs: true`; filter by `metadata.checkpoint_ns === "sub:<agent>:<call_id>"` in `ActivityTimeline`. |
| Semantic-search routing | Naive list-all registry breaks once subagent count > ~10. | `find_agent(query) → top-3` + `transfer_to_agent(id, task)` tools on the supervisor; `pgvector` + `agent_configs.embedding`. |
| `@agent-name` direct addressing | Escape hatch when the router routes wrong. | Frontend parses `@name`; passes `force_agent` in run config; router bypasses LLM if set. |
| User-configurable sub-sub-agents | Today only fixed `research-agent` + `summarizer`. | `sub_subagents` table; agent-config form gains a tab; pass through to `create_deep_agent(subagents=[...])`. |
| Inline "Test" panel on agent form | Save-switch-test-switch-back loop is annoying. | `POST /agents/test` builds a transient deepagent and runs one user message, no persistence. |
| Strict lock-config-per-thread | Snapshot + warn is shipped; replay is not. | `agent_config_versions` history table; refactor `_load_agent_full(agent_id)` → `(agent_id, version)`. |
| HITL via `HumanInTheLoopMiddleware` | LangChain v1 ships this natively now. | Swap custom wrapper for `middleware=[HumanInTheLoopMiddleware(interrupt_on=…)]`; map `HITLRequest` → existing frontend payload (or update `HitlApprovalCard.tsx`). |

Beyond v1.5 (v2 / future): per-step subagent drill-down for time travel, real persistence/memory layer (LangGraph `Store`), NextAuth + subscriptions, pluggable secret backend, cloud deploy. See `DEFERRED.md`.

---

## Where to look in the code

```
backend/src/harness/
  supervisor.py            # the 6-node graph — router_node, stage_runner_node, run_subagent_node, emit_final_node, etc.
  router_prompt.py         # the PlanLLM-shaped routing prompt
  subagent_dispatch.py     # invoke_subagent() — checkpoint_ns isolation, transcript capture, version snapshot
  subagent_factory.py      # build_subagent() — create_deep_agent + per-tool HITL wrapper
  skill_loader.py          # SKILL.md folder reader + always/discoverable load modes
  control_plane/           # Starlette routes for /agents /skills /mcps /threads /settings
  bootstrap.py             # lifespan: migrations, PostgresSaver.setup, app wiring
  tools/                   # builtin catalog + fixed sub-sub-agents (research-agent, summarizer)

frontend/components/chat/
  Chat.tsx                 # useStream wiring, branching, edit-to-fork
  ActivityTimeline.tsx     # groups activity_log events by AIMessage id (per-turn timeline)
  SubagentCard.tsx         # one card per dispatched subagent; in-progress shimmer; expandable transcript
  HitlApprovalCard.tsx     # approve / reject / edit-args UI for tool_approval interrupts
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
