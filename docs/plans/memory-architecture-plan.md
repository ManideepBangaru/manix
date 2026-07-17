# Personal Harness — Memory Architecture Plan

**Status:** Design locked. Ready for implementation.
**Owner:** [you]
**Last updated:** 2026-05-21
**Resumable from:** Claude Code, cold start. Read top to bottom.

---

## 0. Context for cold readers

This is the memory subsystem of a personal agent harness. The harness lets the
user create domain-specific agents (movie recco, fitness coach, etc.) from a
Next.js frontend, each with its own MCPs, skills, system prompt, and tools.

**The memory layer is not embedded in the harness. It is a standalone MCP
server that any MCP-speaking client can connect to** — the harness, Claude
Desktop, ChatGPT (when it speaks MCP), or any future LLM frontend. This is
the central architectural decision and the reason for everything else below.

**Stack:**
- Backend: Python (`uv`), Postgres + pgvector.
- Memory server framework: **FastMCP** (the standalone `fastmcp` package).
- Harness framework: LangGraph + LangChain + **`langchain-mcp-adapters`**
  (the client-side bridge that converts MCP tools into LangChain tools).
- Frontend: Next.js.

---

## 1. Architecture invariant — the two-app rule

**The memory server and the harness are two separate applications.**

Concretely:
- Two top-level folders, each with its own `pyproject.toml`.
- Two processes running independently. Memory server can run while the harness
  is down; harness restarts don't touch memory state.
- They communicate over MCP (streamable HTTP on localhost in dev).
- The memory server is *useful on its own*. Even before the harness exists,
  point Claude Desktop at the memory server and you have cross-session memory.

**Why this is an invariant, not a recommendation:**

1. The whole point of the harness was to *unify* memory across providers. If
   memory lives inside the harness, only the harness can use it — the original
   fragmentation problem is rebuilt with you as the new silo.
2. Tomorrow you (or anyone) might write a different harness, or none at all,
   and still want the memories. The MCP server is the persistent asset; the
   harness is the disposable client.
3. The auth and multi-tenancy boundary needed for the subscription pivot is
   already where it should be — at the server boundary, not retrofitted onto
   an embedded library.

**This invariant forbids:**
- Importing memory storage code into the harness as a library.
- Direct Postgres access from the harness for any of Tiers 2/3/4.
- Bypassing the MCP layer "just for performance" without measuring first.
- Building the *server* with `langchain-mcp-adapters` (it's a client lib).
- Building the *harness's* memory access with `fastmcp` (it's a server lib).

**This invariant permits:**
- The harness keeping its own DB connection for LangGraph's checkpointer (Tier 1).
- A thin client cache inside the harness for hot reads (with explicit TTL).

---

## 2. Memory architecture

Four tiers. Tier 1 lives in the harness; Tiers 2–4 live in the MCP server.

| Tier | Role | Owned by | Backed by |
|------|------|----------|-----------|
| 1 | Working memory (per-thread messages + agent state) | **Harness** | LangGraph `PostgresSaver` |
| 2 | Long-term semantic store (user-global + agent-local facts) | **MCP server** | pgvector |
| 3 | Episodic event log (document interactions, decisions) | **MCP server** | Postgres tables with vector columns |
| 4 | Procedural overlay (per-user behavior tuning) | **MCP server** | Postgres table; rendered into prompts client-side |

Tier 5 (temporal knowledge graph via Graphiti) is **deferred** until "agent
has stale facts" becomes real pain.

### 2.1 The namespace tuple (locked)

Every fact stored in Tier 2/4 uses this shape:

```
(owner_user_id: UUID, scope: "global" | "agent", agent_id: str | "*", memory_type: "semantic" | "procedural")
```

Examples:
- `(user_id, "global", "*", "semantic")` — identity, preferences, style
- `(user_id, "agent", "movie_recco", "semantic")` — agent-specific facts
- `(user_id, "agent", "movie_recco", "procedural")` — behavior overlay

Changing this tuple later is a data migration. It's the minimum shape that
survives the multi-tenant pivot. **Locked.**

### 2.2 Visibility defaults (enforced by the server)

- `(_, "global", "*", _)` → readable by every client/agent for that user.
- `(_, "agent", X, _)` → readable only when the client identifies as agent X.
- Episodic events → never auto-loaded; queried on demand via tool.
- Procedural overlay → readable only by the agent it's scoped to.

The MCP server enforces these. Clients ask for what they want; the server filters.

---

## 3. MCP server interface

### 3.1 Tools (LLM-invokable)

**Reads (v1):**
- `recall_user_facts(scope?, agent_id?) -> List[Fact]`
- `recall_recent_documents(agent_id?, k=10) -> List[DocInteraction]`
- `recall_similar_documents(query_text, k=5) -> List[DocInteraction]` *(server embeds; lands in Step 2)*
- `get_procedural_overlay(agent_id) -> str` *(returns empty list in v1 — extractor doesn't exist yet)*

**Writes (v1):**
- `record_fact(scope, agent_id?, fact, confidence?) -> fact_id`
- `record_document_interaction(doc_summary, context_tags?) -> interaction_id`
- `update_document_feedback(interaction_id, feedback)` — feedback ∈ `like|dislike|neutral`

**Deferred to "first non-document episodic event type":**
- `record_event(event_type, content, tags?) -> event_id`
- `search_episodic(query, time_window?) -> List[Event]`
- `episodic_events` table

Tier 3 in v1 is **document interactions only**. The generic events surface
is a speculative scaffold without a concrete second event type, so we
defer it. Re-evaluate when a real second event type emerges (rejected
major recommendation, bug report against agent behavior, etc.).

### 3.2 Resources (auto-loadable by capable clients)

- `memory://user/profile` — assembled user-global semantic facts as a prompt block
- `memory://user/agent/{agent_id}/profile` — agent-scoped facts
- `memory://user/agent/{agent_id}/overlay` — procedural overlay fragment

Resources are the killer feature for Claude Desktop: attach
`memory://user/profile` once and the assistant just knows you, forever.

### 3.3 Auth (v1)

Bearer token from environment variable. The server derives `owner_user_id`
from the token, **never** from a tool parameter. Clients cannot address another
user's memory by changing arguments.

For the subscription pivot: swap bearer for OAuth. The `owner_user_id`
derivation point is unchanged.

---

## 4. Document feedback feature spec

### 4.1 User flow

1. User drops a document in the chat (PDF, markdown, text).
2. Harness kicks off background analysis (sync for v1 — see D1).
3. Harness posts a summary + 3-5 takeaways to chat.
4. UI shows like / dislike / neutral chips under the summary.
5. User clicks one (or skips — NULL ≠ neutral).
6. Frontend calls a **harness control-plane route** (e.g.
   `POST /threads/{tid}/feedback`) — *not* the memory server directly. The
   harness route validates ownership of the thread + interaction and then
   calls `update_document_feedback` on the memory server using the
   server-side bearer token. The browser never sees the memory-server
   token or URL. See ADR-0002.
7. On the next document or related query, the agent calls
   `recall_recent_documents` and `recall_similar_documents`, surfaces relevant
   prior feedback in its reasoning context.

### 4.2 Storage (inside the MCP server)

```sql
CREATE TABLE document_interactions (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id       UUID NOT NULL,
  agent_id      TEXT NOT NULL,
  thread_id     TEXT,
  doc_ref       TEXT,
  doc_summary   TEXT NOT NULL,
  feedback      TEXT CHECK (feedback IN ('like','dislike','neutral')),
  context_tags  TEXT[],
  embedding     VECTOR(1536) NOT NULL,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX doc_int_user_agent_recent
  ON document_interactions (user_id, agent_id, created_at DESC);
CREATE INDEX doc_int_embedding
  ON document_interactions USING ivfflat (embedding vector_cosine_ops);
```

**Schema decisions (locked):**
- Embed `doc_summary`, not the raw document.
- `feedback` is nullable. NULL ≠ 'neutral'.
- `context_tags` filled by the agent at write time.
- This table is **not** exposed through generic key-value memory APIs; it's
  first-class structured data served by dedicated tools.

---

## 5. Implementation order

Each step has a definition of done. Don't move on until DoD is green.

### Step 1 — Bootstrap the MCP server (Tier 2 read + write)

**Goal:** memory server runs, holds your facts, any MCP client can both
**read** and **write** Tier 2 facts. The tell-once-remember-forever loop
is closed end-to-end from Day 1, without depending on the extractor
(Step 6) or the harness (Step 4).

- [ ] `uv init memory-server`; add `fastmcp`, `psycopg[binary]`, `pgvector`.
  (No `openai` yet — embeddings deferred to Step 2 per §6 D3.)
- [ ] Spin up Postgres via `docker-compose.yml`. Use the
  `pgvector/pgvector:pg16` image. Init script creates two databases
  (`harness`, `memory`) and runs `CREATE EXTENSION vector` in `memory`
  (per §6 D8).
- [ ] Define namespace schema (`semantic_facts` table for Tier 2;
  `procedural_overlays` empty hook table for Tier 4).
- [ ] Implement **read** tool: `recall_user_facts(scope?, agent_id?)`.
- [ ] Implement **write** tool: `record_fact(scope, agent_id?, fact, confidence?)`.
  Writes a row with `superseded_by = NULL`. Idempotent on exact-text
  duplicates (skip insert + return existing id). This is what makes the
  loop closeable — without a write tool, no LLM client can persist what
  the owner says in conversation.
- [ ] Implement `memory://user/profile` resource. Its body has **two
  sections**:

  ```
  # What you know about the user
  - <fact 1>
  - <fact 2>
  ...

  # How to update what you know
  When you learn a new fact about the user during this conversation
  (their name, preferences, work context, recurring constraints), call:
    record_fact(scope="global", fact="<the new fact>")
  Do NOT re-record facts already listed above.
  ```

  The write-instruction half is what nudges Claude Desktop (and any
  other LLM client) to actually call `record_fact` when the owner
  introduces themselves or shares a preference. Without this preamble,
  the tool exists but goes unused.
- [ ] Manually seed 5–10 facts about yourself via psql (still useful as
  starter data — gets the resource non-empty on first attach).
- [ ] Wire bearer-token auth from env var. `owner_user_id` is derived
  from the token, never from a tool argument.
- [ ] Point Claude Desktop's MCP config at `http://localhost:8765/mcp`
  (bonus surface; not the proof gate).

**DoD (gate):** all of the following pass via MCP Inspector
(`npx @modelcontextprotocol/inspector`) connected to
`http://localhost:8765/mcp`:

1. Inspector lists `recall_user_facts`, `record_fact`, and the
   `memory://user/profile` resource.
2. Reading the resource returns the assembled profile (seeded facts +
   the write-instructions section).
3. Calling `recall_user_facts(scope="global")` returns the seeded
   facts.
4. **Write-loop test:** call `record_fact(scope="global", fact="The
   owner prefers terse responses")`. Re-read the resource. The new
   fact appears. Restart the memory-server container.
   Re-read the resource. The new fact is still there.

**DoD (bonus / not a gate):** Claude Desktop attaches
`memory://user/profile`, you tell it "my name is X" in one thread, you
open a new thread the next day and ask "what do you know about me?" —
the name comes back. This is the cross-thread persistence loop that
the owner asked about. It works iff (a) Claude.ai plan tier supports
remote HTTP MCP integrations, and (b) Claude chooses to call
`record_fact` when given the write instruction in the resource. See
ADR-0003.

**This step is independently useful — including the write half.** Even
before the harness exists, any MCP-speaking client with the resource
attached can both read your facts and persist new ones across threads.
Inspector proves the surface is real and durable; Claude Desktop is
the first end-user demo of the full tell-once-remember-forever loop.

### Step 2 — Episodic + document feedback (Tier 3)

**Goal:** memory server can record and recall document interactions.

- [ ] Add `document_interactions` table.
- [ ] Implement `record_document_interaction`, `update_document_feedback`.
- [ ] Implement `recall_recent_documents`, `recall_similar_documents`.
- [ ] Smoke test from Claude Desktop or `mcp inspector`.

**DoD:** can record a doc interaction via MCP and retrieve by similarity.

### Step 3 — Bootstrap the harness with Tier 1 only

**Goal:** an agent runs, durably, with no memory beyond conversation history.

- [ ] `uv init harness`; add `langgraph`, `langgraph-checkpoint-postgres`,
  `langchain`, `langchain-mcp-adapters`.
- [ ] Wire `PostgresSaver` to a separate `harness` Postgres schema (keep
  checkpointer state cleanly separated from memory-server state).
- [ ] Build one toy ReAct agent.

**DoD:** thread resume across process restart works.

### Step 4 — Connect harness to memory server

**Goal:** harness agents read user facts at every turn.

- [ ] `MultiServerMCPClient` configured to talk to the memory server.
- [ ] Agent pre-model hook calls `recall_user_facts` and injects results into
  the system prompt.
- [ ] Thin client cache (LRU + TTL) for the user profile.

**DoD:** harness agent passes the same "what do you know about me?" test that
Claude Desktop passed in Step 1.

### Step 5 — Document feedback in the harness UI — **DEFERRED (2026-05-23)**

**Status:** Deferred per [ADR-0006](../adr/0006-defer-step-5-and-trigger-extractor-per-turn.md).
Step 6 was unblocked first because its benefit (semantic memory updates
itself from conversation) is independent of Step 5's UI scope. The four
Step-2 memory-server tools that this step would have driven remain
reachable from Claude Desktop / Inspector / any MCP client; only the
*harness UI* surface is deferred.

**Original goal:** end-to-end document feedback loop from the Next.js frontend.

- [ ] File upload + summary in chat. (deferred)
- [ ] Like/dislike/neutral chips wired to `update_document_feedback`. (deferred)
- [ ] Next-turn retrieval via `recall_recent_documents` and `recall_similar_documents`. (deferred)

**DoD (when un-deferred):** upload doc, give feedback, open new thread,
agent demonstrably recalls the prior feedback when a similar document is
shared.

**Un-defer trigger.** Either (a) a documented need for in-chat document
analysis surfaces, or (b) the owner wants to share a document with an
agent and have its feedback shape future recommendations. See
[DEFERRED.md "Step 5 — Document feedback UI"](../../DEFERRED.md).

### Step 6 — Background extractor (lives in the memory server, in-process)

**Goal:** semantic memory updates itself from episodic data + conversation summaries.

- [ ] `extractor/` submodule inside the memory-server process. **No
  separate worker, no Redis, no arq for v1.** Each tool that writes an
  extract-triggering row calls `asyncio.create_task(extractor.run(...))`
  before returning. See ADR-0004.
- [ ] Triggered by writes to `document_interactions` and by an explicit
  `extract_now` MCP tool the harness calls **after every supervisor turn**
  (chitchat or emit_final). The original "at thread close" trigger was
  swapped for per-turn extraction in [ADR-0006](../adr/0006-defer-step-5-and-trigger-extractor-per-turn.md);
  the harness has no thread-close concept and a scheduler is forbidden
  by ADR-0004.
- [ ] **Structured `source` values** on `semantic_facts` (locked per ADR-0006):
  - `doc:{interaction_id}` — document-derived facts.
  - `thread:{thread_id}:up_to_msg:{message_id}` — thread-derived facts.
  The extractor uses the highest `up_to_msg` for a thread as its cursor;
  empty transcript slices skip the LLM call entirely.
- [ ] **Cheap pre-LLM guards** (also locked per ADR-0006): skip if `<2`
  new messages in the slice, skip if last extract for this thread was
  `<30s` ago, skip if the slice contains no user assertions.
- [ ] Conflict policy: **never hard-delete.** A new conflicting fact gets
  a new row with `superseded_by` set on the loser. The current-truth view
  is `WHERE superseded_by IS NULL` (default in `recall_facts`; opt-in flag
  for audit tools). Confidence scores break ties at extraction time —
  equal-or-lower confidence proposals are dropped, not appended. Errors
  are caught and logged via structlog; they never propagate to the
  original write's response.
- [ ] Idempotency: extractor reads "what facts have not yet been derived
  from this source cursor" and writes only the new ones; reruns after a
  process restart are no-ops.
- [ ] **Sync semantics differ by call site** (ADR-0006): document-write
  triggers use `asyncio.create_task(...)` (fire-and-forget per ADR-0004);
  the `extract_now` tool **awaits** the extractor inline so the harness
  knows memory is consistent for the next turn.

**DoD:** mention a new fact in a thread, send one more turn (which
triggers the post-turn `extract_now`), new thread sees the fact via
`recall_user_facts`. Conflict path: a contradicting fact gets `superseded_by`
set on the older row; default recall returns the new one.

**Upgrade trigger for `arq` + Redis:** multi-user, slow extractions worth
removing from any sync path, retry semantics beyond rerun-on-trigger, or
cron-style scheduled extraction.

### Step 7 — Tier 4 (procedural overlay) and beyond

**Deferred** until a second user exists or a clear behavioral signal demands it.
The overlay is rendered into the system prompt by the client (harness or Claude
Desktop), not interpreted by the server.

---

## 6. Open decisions

| # | Decision | When | Default if forced |
|---|----------|------|-------------------|
| D1 | Sync vs async document analysis | Before Step 5 | Sync; migrate when latency > ~3s p50 |
| D2 | Job queue (if async) | When D1 = async | `arq` |
| D3 | Embedding model + dimension | Before Step 1 | `text-embedding-3-small` (1536) |
| D4 | Memory-server transport | Before Step 1 | Streamable HTTP |
| D5 | Auth scheme v1 | Before Step 1 | Bearer token from env |
| D6 | Extractor trigger frequency | Before Step 6 | On thread close + on episodic insert; rate-limited |
| D7 | Repo layout | Before Step 1 | Monorepo: `apps/memory-server/`, `apps/harness/` |
| D8 | Memory server's Postgres: shared with harness or separate | Before Step 1 | **Same instance, separate databases** (`harness`, `memory`) — keeps the ADR-0001 two-app boundary at the DB level, makes the future cloud/standalone-product move a single `DATABASE_URL` swap, near-zero ops cost over schemas. Use the `pgvector/pgvector:pg16` image and a `postgres-init.sh` that creates both DBs and runs `CREATE EXTENSION vector` in `memory`. |

---

## 7. Deferred (explicitly not now)

- Tier 5 — temporal knowledge graph (Graphiti).
- Cross-user memory sharing.
- Procedural memory updates from implicit feedback signals.
- Embedding model versioning / re-embedding pipeline.
- PII redaction in the extractor.
- OAuth (bearer token until a second user exists).

---

## 8. Repo layout

```
your-project/
├── apps/
│   ├── memory-server/              # App 1: standalone MCP server
│   │   ├── pyproject.toml
│   │   ├── src/memory_server/
│   │   │   ├── server.py           # FastMCP entrypoint
│   │   │   ├── tools.py            # @mcp.tool definitions
│   │   │   ├── resources.py        # @mcp.resource definitions
│   │   │   ├── storage/
│   │   │   │   ├── semantic.py     # Tier 2
│   │   │   │   ├── episodic.py     # Tier 3
│   │   │   │   └── procedural.py   # Tier 4 (stub)
│   │   │   ├── extractor/
│   │   │   │   ├── worker.py
│   │   │   │   ├── prompts.py
│   │   │   │   └── conflict.py
│   │   │   └── auth.py
│   │   └── migrations/
│   │
│   └── harness/                    # App 2: agent platform (MCP client)
│       ├── pyproject.toml
│       ├── src/harness/
│       │   ├── agents/
│       │   ├── checkpointer.py     # Tier 1 (PostgresSaver wrapper)
│       │   ├── memory_client.py    # MultiServerMCPClient + cache
│       │   └── api/                # FastAPI/whatever serves the Next.js front
│       └── frontend/               # Next.js
│
└── docker-compose.yml              # Postgres + both apps for local dev
```

---

## 9. First commit checklist (hand to Claude Code tomorrow)

1. Create the monorepo skeleton in §8.
2. `cd apps/memory-server && uv init && uv add fastmcp "psycopg[binary]" pgvector openai`.
3. Spin up Postgres via `docker-compose.yml`; enable `pgvector`.
4. Write migration `001_semantic_store.sql` and `002_document_interactions.sql`.
5. Implement `server.py` with `FastMCP("memory")` and one tool: `recall_user_facts`.
6. Implement `memory://user/profile` resource.
7. Seed 5–10 facts manually.
8. Configure Claude Desktop to connect to the server.
9. **Stop. Verify the "what do you know about me?" test passes from Claude
   Desktop before writing any harness code.**

---

## 10. Things to push back on

If Claude Code (or future-you) tries to do any of the following, stop and re-read:

- **Move memory code into the harness.** Violates §1 invariant.
- **Add direct Postgres access from the harness for Tiers 2/3/4.** Violates §1.
- **Use `langchain-mcp-adapters` to build the *server*.** Wrong tool — that's a
  client-side library. Use FastMCP for the server.
- **Use the official `mcp` Python SDK directly when FastMCP fits.** Lower-level,
  more boilerplate, no current advantage for this project.
- **Build the harness before the memory server is independently usable from
  Claude Desktop.** Step 1's "useful on its own" test is non-negotiable.
- **Build the extractor before manually seeding semantic memory.**
- **Use `BaseStore` for document interactions.** It's structured domain data,
  not key-value memory.
- **Add a third-party memory library (mem0, Zep, Letta).** Stack is native.
- **Hard-delete superseded facts.** Always supersede; never delete.
- **Skip `context_tags` on document interactions.** Cheap to fill now,
  expensive to backfill.
- **Embed raw documents instead of summaries.**
- **Pass `owner_user_id` as a tool argument.** Always derive from auth context.
