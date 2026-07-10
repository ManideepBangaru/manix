# Manix (Personal Agent Harness) — Architecture Evaluation

**Mode:** EVALUATE · **Date:** 2026-07-08 · **Scope:** the code as it exists on `fix-elicitation-calibration` (backend `src/harness`, `apps/memory-server`, frontend, compose topology) — evaluated against the locked v1.0/v1.5 design in `ARCHITECTURE.md` and the ADRs.

---

## 0. Executive Summary

**Verdict: strong B+.** For a solo-mode local system, this codebase is well above the bar — the hard invariants (shared checkpointer, `checkpoint_ns` isolation, deterministic `call_id`s for HITL resume, lock-config-per-thread, replay-safe `ask_user`) are implemented correctly and *documented at the point of subtlety*, which is rare. The memory server as a standalone MCP service with fail-soft clients is the best architectural decision in the repo.

The weaknesses cluster in two places:

1. **The fan-out path has no failure design.** One subagent raising (MCP server down, provider 500) kills the *entire* multi-agent turn; there is no timeout anywhere on the hot path. This is the single highest-impact fix available.
2. **A correctness bug shipped with the v1.5 migration:** the seeded `routing_prompt` in `001_init.sql` still instructs the model to call `transfer_to_*` tools and gets appended verbatim to the v1.5 structured-output router prompt as "additional guidance" — actively contradicting the current contract on every routed turn.

The first component to saturate is not request throughput (solo mode has ~1000× headroom) but **per-thread checkpoint growth**: `activity_log` is cumulative by design and embeds full subagent transcripts (up to 120 messages × 4 KB per call), so long threads bloat every subsequent checkpoint write and the history endpoint.

Biggest risk: none of the four published ports has real auth — acceptable on localhost, a LAN exposure as written (`0.0.0.0` binds).

**First action:** migration `004` to rewrite the seeded routing prompt, plus try/except + timeout around `invoke_subagent`. Both are < 1 day combined.

---

## 1. Context & Assumptions (What)

- Single user (`owner_id = 'me'`), local Docker Compose, design locked at v1.0 with a documented v1.5 supervisor evolution (Router-Plan-Dispatch replacing ReAct `transfer_to_*`).
- Stack as locked in CLAUDE.md: LangGraph Server runtime + custom Starlette control plane in-process, `deepagents` subagents, `AsyncPostgresSaver`, pgvector memory server over MCP, Next.js frontend.
- ~8.6 K lines of Python/SQL across backend + memory-server; ~90 tests; **no CI pipeline**.
- Assumption (stated, correctable): usage is ~20–200 supervisor turns/day, 1–3 concurrent turns peak, subagent registry K ≤ ~10.

## 2. Requirements

**Functional (implemented):** routed chat (chitchat vs. delegate), parallel/sequential staged fan-out with typed cross-stage dependencies, HITL tool approval + batched `ask_user` clarification cards, skills (always/discoverable), per-agent MCP servers, persistent semantic memory with post-turn extraction, thread titling, config-drift banner, time-travel history.

**Non-functional (implicit — nowhere stated as targets):** availability "my laptop is up" (~99% is honest), p95 turn latency dominated by LLM calls, data durability = one Docker volume. §7 makes these explicit; today the repo has **no stated SLO and no backup story**.

## 3. Capacity Model

> 1 user × ~100 turns/day ≈ 0.001 RPS average; peak concurrency ~3 in-flight turns. A delegate turn = 1 router call + 1–N subagent runs (each a multi-step ReAct loop) + 1 extractor call (rate-limited to 1/30 s/thread) + occasional title call. Postgres sees tens of writes per turn (checkpoints). **Verdict: request-rate headroom is ≳1000×; capacity is not the constraint.**

The scaling axes that actually bind, in order:

| Axis | Where it bites | Current posture |
|---|---|---|
| **Checkpoint size per thread** | `activity_log` is cumulative and embeds subagent transcripts (`_TRANSCRIPT_MAX_MESSAGES = 120` × 4 KB each) → every later checkpoint write rewrites a growing blob; `GET /harness/threads/{id}/history` returns up to 200 checkpoints *each carrying the full message list* — O(n²) payload growth with thread length | Unbounded. **First saturator.** |
| Subagent registry size K | `build_supervisor` compiles *all* visible agents (naive list-all, per design) incl. MCP `get_tools()` round-trips; router prompt grows with K | Fine to K≈10–20; `find_agent` swap already planned in DEFERRED.md |
| Fan-out width per plan | Router can emit arbitrarily many stages × tasks; nothing caps dispatched subagent runs per turn | Unbounded — cost + latency blast radius |
| Postgres connections | Three pools to one instance: SQLAlchemy (10+10), psycopg checkpointer (20), plus the LangGraph runtime's own pool | ~50 of default 100 max_connections; fine at 1 replica, audit before adding workers |

## 4. Architecture (How)

Logical view — the deployed system matches the documented design, which itself deserves credit:

```mermaid
flowchart LR
  subgraph FE [frontend :3000]
    UI[Next.js chat + admin]
  end
  subgraph BE [backend :2024]
    LG[LangGraph Server runtime]
    CP[Starlette control plane<br/>/agents /skills /threads /settings]
    SUP[Supervisor StateGraph<br/>router → stages → emit_final]
    SUB[deepagents subagents<br/>skills + builtins + MCP tools]
  end
  MEM[memory-server :8765<br/>FastMCP, bearer auth]
  PG[(Postgres 16 + pgvector<br/>harness DB + memory DB)]
  RD[(Redis 7<br/>stream broker)]
  OL[Ollama on host]
  EXT[External MCP servers / LLM APIs]

  UI -- "SDK: threads/runs/stream" --> LG
  UI -- "REST JSON" --> CP
  LG --> SUP --> SUB
  SUP -- "MCP (recall_user_facts, extract_now)" --> MEM
  SUB -- "MCP tools" --> EXT
  SUB -- "host.docker.internal" --> OL
  LG --- RD
  LG & CP -- "checkpoints + control tables" --> PG
  MEM -- "memory DB" --> PG
```

The supervisor turn (delegate mode): `router` (structured output, trailing-6 window) → `stage_runner`/`fan_out` (Send-based parallel dispatch, server-side splicing of `depends_on_stages`) → `run_subagent` (isolated `checkpoint_ns = sub:{name}:{call_id}`) → `collect_stage` loop → `emit_final` (verbatim pass-through, no re-polish). This is a genuinely better design than the v1.0 ReAct supervisor it replaced: routing is one cheap Haiku call instead of a ReAct loop, parallelism is explicit, and subagent messages never pollute the parent thread's channel.

**Layer notes (what's good, per file):**
- `checkpoint.py` — single process-wide `AsyncPostgresSaver` on a real pool. Correct, and the docstring explains *why* (hot-reload/idle-reap). ✔
- `subagent_dispatch.py` — deterministic `call_id` sealed into plan state so HITL resume re-enters the same checkpoint stream. This is the subtlest invariant in the system and it's handled right. ✔
- `supervisor.py` reducers — `_reset_or_extend`/`_merge_stage_outputs` with `None`-as-reset solve the per-turn-vs-cumulative channel problem cleanly (ADR-0005). ✔
- `tools/ask_user.py` — replay-safe batch cap via deterministic request-id hashing; validation ordered *before* budget consumption. Thoughtful. ✔
- `memory_client.py` — fail-soft with asymmetric TTLs (60 s positive / 5 s negative). Textbook. ✔
- `_attach_initial_files` monkeypatches `graph.ainvoke` — the one fragile seam in the factory; breaks silently if callers use `astream` (which `invoke_subagent` does! — verify seed files actually load on the streaming path). ⚠

## 5. Rubric Scores

| Dimension | Score | Evidence | Biggest gap |
|---|---|---|---|
| Scalability | **3** | Stateless-enough compute at 1 replica; capacity model trivially satisfied; DEFERRED.md documents the K-scaling next step | Unbounded `activity_log`/transcript growth in checkpoints; O(n²) history payload; no fan-out cap |
| Cost-effectiveness | **3** | Haiku router (right-sized), extractor rate-limited 30 s/thread, local infra ≈ $0 | No cap on subagent dispatches per plan; no per-turn token budget or attribution; every turn also pays an extractor LLM call |
| Reusability | **4** | Memory server is a self-contained MCP service any client can mount; skills are portable folder packs; control plane is clean REST + Pydantic | MCP content-block unwrapping hand-rolled in two shapes; `_detect_transport` duplicated; no OpenAPI spec published |
| Security | **2** | Secrets as env-var refs (never DB) ✔; memory server bearer + constant-time compare + owner-from-token ✔ | Control plane and LangGraph API have **zero auth**; identity = spoofable `X-Harness-User` header; all four ports published on `0.0.0.0` (LAN-visible); compose bakes default token `dev-token-change-me`; `python_exec` is raw `exec()` (acknowledged in-code) |
| Decoupling | **4** | Memory behind MCP with fail-soft client; interrupt payload contracts documented at both ends; lock-config-per-thread protects the past | Frontend↔backend payload shapes coupled by convention ("do not reshape without updating that file") not by shared schema; control plane in-process with runtime (by design, fine) |
| Reliability & failure design | **2** | Memory path degrades gracefully; healthchecks + dependency ordering in compose; interrupt/resume solid | **No timeout on any LLM/subagent/MCP call; one subagent exception fails the whole turn; router structured-output failure unhandled; no backup/restore story for `pgdata` (RPO = ∞)** |
| Observability | **4** | LangSmith from day one, per-agent projects, tags/metadata on every dispatch, structlog everywhere, `activity_log` doubles as a run ledger | No correlation/request-id on control-plane logs; no metrics/alerts (acceptable local); extractor outcomes logged but not surfaced anywhere queryable |
| Agent-readiness | **3** | Memory server is MCP-native (already a tool surface); agents mount arbitrary MCP servers; control plane is stateless JSON | Control-plane auth assumes a trusted human/browser; no published machine-readable schema; `POST /agents/test` is the only capability a non-UI caller can't discover |

## 6. Scalability Plan

**Bottleneck analysis:** first saturator is **checkpoint row growth on long threads**, not traffic. Every node that touches `activity_log` rewrites the full accumulated list into the checkpoint writes, and `subagent_finished` events embed transcripts up to ~500 KB per call. A 50-turn thread with multi-agent fan-outs will produce multi-MB checkpoints and a `history` endpoint response in the tens of MB. **Pre-planned response:** keep `activity_log` events but move `transcript` out of graph state — write it to a side table keyed by `call_id` at dispatch time and have the frontend fetch it lazily (it already backfills from `subagent_finished`; the seam exists).

Pattern-per-layer (playbook §2): everything sits at pattern 1–2 (single instance, vertical) and *should* — with two named triggers: (a) subagent registry K > ~15 or router prompt > ~4 K tokens → adopt the deferred `find_agent` semantic-search registry; (b) a second app replica ever → all four in-process caches (`supervisor._cache`, `subagent_factory._cache`, `memory_client._cache`, `_snapshotted`, `_seen_request_ids`) must move to Redis or become per-request. Today they're correct *only* because there is exactly one process. Also note `_snapshotted` and `_last_extract_ts` grow monotonically per process — harmless at this scale, but they're unbounded dicts; an LRU bound is one line.

## 7. Reliability & DR

**SLO (proposed, currently unstated):** 99% ("laptop-grade") is honest and adequate. Say it in ARCHITECTURE.md so nobody accidentally engineers for more.

**Failure behavior per component — the gap table:**

| Component down / failing | Today | Should be |
|---|---|---|
| One subagent errors mid-fan-out | Exception propagates from `run_subagent_node` → **whole graph run fails**, sibling results lost | try/except in `run_subagent_node` returning a placeholder `stage_result` (the `build is None` branch already models exactly this shape — reuse it). **Must re-raise `GraphInterrupt`** so HITL still bubbles |
| Subagent / MCP tool hangs | Turn hangs forever — no timeout on `build.graph.astream`, `model.astream`, or `httpx` inside MCP adapters | `asyncio.timeout(N)` per subagent dispatch (e.g. 180 s), per-tool timeouts where configurable |
| Router LLM returns unparseable output | `with_structured_output` raises → turn fails | Catch → fall back to chitchat with an apology line (the fallback path already exists for unknown agents; extend it) |
| Memory server down | Degrades silently to no-memory ✔ (best-in-repo) | — |
| Postgres down | Everything down (correct — it's the spine) | Document it; healthcheck already gates startup ✔ |
| **`pgdata` volume lost** | **All threads, checkpoints, agents, memories gone. RPO = ∞, restore never tested** | Nightly `pg_dump` of both DBs to a host folder + one documented, once-executed restore. This is the cheapest insurance in the whole review |

RTO/RPO verdict: baseline tier (daily snapshot, RPO ≤ 24 h, RTO = hours) is the right target for v1; anything more is over-engineering. Region strategy: N/A (single machine) — by design, fine.

## 8. Cost Drivers

Per the no-pricing-from-memory rule: **no dollar figures are claimed here and none were live-searched** — infra is local (≈ $0 marginal) so the entire cost surface is LLM API tokens. Qualitatively, per delegate turn you pay: 1 router call (Haiku — right-sized, good call) + Σ subagent ReAct loops (each agent's configured model — this dominates) + 1 extractor call (guarded by 30 s/thread rate limit + min-2-messages) + occasional title/embedding calls. Two concrete levers:

1. **Cap the plan** (max stages, max tasks/stage — e.g. 3×4). Today a router hallucination can fan out an unbounded number of subagent runs; the cap is 5 lines in `router_node` validation and doubles as a latency guard.
2. **Token attribution exists for free in LangSmith** (per-agent projects already split it) — actually look at it monthly before optimizing anything else.

## 9. Decoupling & Contracts

Sync-chain audit: longest synchronous chain is UI → LangGraph run → subagent → external MCP tool (3 hops) — justified, it *is* the product. The memory MCP hop is fire-and-forget or cached — good. Contract inventory: interrupt payloads (`tool_approval`, `ask_user`) are documented at both ends but enforced only by convention; the resume payloads are position-matched arrays with defensive handling on mismatch (good). The one contract violation found: **`001_init.sql` seeds a `routing_prompt` written for the v1.0 `transfer_to_*` supervisor**; `build_router_system_prompt` appends it verbatim to the v1.5 router prompt as "Additional guidance from the user", so every existing DB tells the structured-output router to call tools that don't exist and to "relay tool results verbatim". Migrations are `ON CONFLICT DO NOTHING`, so this doesn't self-heal. Fix with `004_reset_routing_prompt.sql` (set to `''` or a v1.5-appropriate default).

## 10. Observability & Traceability

Strong. LangSmith wired from day one with per-agent projects and per-call tags (`call:`, `thread:`, `version:`) — "what ran, when, with what inputs" is answerable. `activity_log` doubles as a durable run ledger that survives reload/time-travel. Gaps worth one afternoon: a request-id middleware on the control plane (structlog `contextvars` binding), and surfacing extractor outcomes (`inserted/superseded/skipped`) somewhere visible — right now memory quality is only debuggable via logs.

## 11. Agent-Readiness

The memory server passes the tool-exposability test outright (MCP-native, boundary auth, owner-from-token). Subagent capabilities are reachable via the LangGraph SDK surface, which is machine-usable today. The control plane fails on two of four criteria: no non-human auth story and no published schema. Both fall out of the multi-tenant work anyway — don't do them early, but list them on the flip ledger (§12).

## 12. Roadmap & One-Way-Door Watch

**Ranked fixes (impact ÷ effort):**

| # | Change | Moves | Effort | Unlocks |
|---|---|---|---|---|
| 1 | Migration 004: replace stale seeded `routing_prompt`; align seed with v1.5 | Correctness (routing quality on every delegated turn) | ~1 h | — |
| 2 | Failure-isolate the fan-out: try/except (re-raising `GraphInterrupt`) + `asyncio.timeout` per `run_subagent`; catch router structured-output errors → chitchat fallback | Reliability 2→4 | 0.5–1 d | Partial results survive; no hung turns |
| 3 | Blast-radius caps: max stages/tasks in plan validation; move subagent transcripts out of `activity_log` state into a side table (lazy-fetch) | Scalability 3→4, Cost | 1–2 d | Long threads stop bloating checkpoints; history endpoint stays flat |
| 4 | Local hardening: bind all compose ports to `127.0.0.1:`; stop publishing 5432/8765 to host; refuse to boot on `dev-token-change-me`; shared static token on `/harness/*` routes | Security 2→3.5 | 0.5–1 d | Safe on any LAN |
| 5 | CI (ruff + pyright + pytest + vitest on PR) and nightly `pg_dump` with one tested restore | Reliability, hygiene | 1 d | The ~90 existing tests start earning rent; RPO ∞ → ≤24 h |

**Multi-tenant flip ledger** (the schema is additive as claimed — these four are *not*, write them down now so nobody believes the flip is free): (a) identity is a trusted header (`current_user_id`) — becomes an auth middleware; (b) all in-process caches assume one replica; (c) `python_exec` is raw `exec()` — needs a real sandbox (already flagged in-code ✔); (d) memory server is one-token-one-owner. None need action today; all need to be *remembered*.

**One-way doors already passed, correctly:** shared-checkpointer + `checkpoint_ns` scheme (renaming it orphans in-flight subagent state — freeze the `sub:{name}:{call_id}` format), `activity_log` event vocabulary (frontend reducer is coupled to `kind` strings — version it if it ever changes), and the extractor's `source` cursor format (locked in ADR-0006, good).

## Where this design is weakest

The system's failure design assumes the happy path. Every hard problem the team chose to solve — replay-safe interrupts, per-turn state reset, config locking — was solved well; the boring problem nobody chose (what happens when a subagent throws or hangs, and where the backups are) wasn't solved at all. A design this careful about *resumability* currently cannot survive one flaky MCP server in a three-agent fan-out without discarding the other two agents' work, and cannot survive a lost Docker volume, period. Fixes #2 and #5 close exactly that gap; until then, the polish is real but sits on an unhandled-exception floor.
