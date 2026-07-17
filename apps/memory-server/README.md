# memory-server

Standalone MCP server that owns the Personal Agent Harness's long-term memory
(Tiers 2–4 of [docs/plans/memory-architecture-plan.md](../../docs/plans/memory-architecture-plan.md)).
Runs as its own process and speaks the
[Streamable HTTP MCP transport](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports#streamable-http);
any MCP-speaking client can use it — the harness, Claude Desktop, MCP
Inspector, future LLM frontends. See
[ADR-0001](../../docs/adr/0001-memory-as-standalone-mcp-server.md) for why
this is a separate app.

**Step 1 surface** (Tier 2 reads):

- Tool `recall_user_facts(scope?, agent_id?)` — returns facts for the
  authenticated owner, filtered by the namespace tuple.
- Resource `memory://user/profile` — assembled user-global semantic facts
  as a prompt block, ready to attach in Claude Desktop or any
  resource-capable MCP client.

**Step 2 surface** (Tier 3 — document interactions):

- Tool `record_document_interaction(agent_id, doc_summary, ...)` — embeds the
  summary with `text-embedding-3-small` and stores the interaction (feedback
  starts NULL). Also fires fire-and-forget extraction over the summary per
  ADR-0004 (the inserted fact, if any, lands in the user's global profile).
- Tool `update_document_feedback(interaction_id, feedback)` — patches the
  user's reaction (`like` / `dislike` / `neutral`) onto a prior interaction.
- Tool `recall_recent_documents(agent_id?, k=10)` — newest interactions
  first.
- Tool `recall_similar_documents(query_text, agent_id?, k=5)` — cosine
  similarity over `doc_summary` embeddings (server embeds the query).

**Step 6 surface** (background extractor — see
[ADR-0006](../../docs/adr/0006-defer-step-5-and-trigger-extractor-per-turn.md)):

- Tool `extract_now(thread_id, transcript)` — awaitable extraction over a
  transcript slice. The harness calls this at the tail of every supervisor
  turn (`chitchat` and `emit_final`) so the next turn sees fresh memory.
  Returns telemetry (`inserted_ids`, `superseded_ids`, `skipped`,
  `skip_reason`) so callers can decide whether to invalidate their
  profile-block cache.

The extractor is idempotent via a structured `source` cursor on
`semantic_facts`:

- `doc:{interaction_id}` — one extraction per document interaction, ever.
- `thread:{thread_id}:up_to_msg:{message_id}` — monotonic per thread.

Conflict policy: never hard-delete. A new fact with strictly higher
confidence than an existing one sets `superseded_by` on the loser; the
default `recall_user_facts` filter (`superseded_by IS NULL`) hides the
older row. Equal-or-lower confidence proposals are dropped, not appended.

Steps 2 and 6 both require `OPENAI_API_KEY` in the server's environment:
Step 2 for embeddings, Step 6 for the OpenAI structured-output extraction
call (`MEMORY_EXTRACTOR_MODEL`, default `gpt-4o-mini`). The relevant tools
surface a clear error without the key. See
[migrations/002_document_interactions.sql](migrations/002_document_interactions.sql)
and [migrations/003_superseded_by.sql](migrations/003_superseded_by.sql)
for the schema and
[docs/plans/memory-architecture-plan.md §4.2 / §5 Step 6](../../docs/plans/memory-architecture-plan.md).

**Step 5 status — deferred** (see
[ADR-0006](../../docs/adr/0006-defer-step-5-and-trigger-extractor-per-turn.md)
and [DEFERRED.md](../../DEFERRED.md)). The harness UI for document
upload + feedback chips is parked; the four Step-2 tools listed above
remain reachable from Claude Desktop / Inspector / any MCP client.
Un-defer when a real driver shows up (in-chat document analysis need,
or feedback-shaped recommendations).

> ⚠ **Upgrading from Step 1**: the postgres image switched to
> `pgvector/pgvector:pg16`. If your `pgdata` volume was initialised under
> the previous `postgres:16-alpine` (musl), Postgres will refuse to start
> against the new image due to a collation mismatch. Reset with
> `docker compose down -v`; `autoseed_if_empty` will rebuild Step 1's facts
> on first boot.

## Quickstart — `docker compose` (recommended)

The server self-bootstraps on startup: creates the `memory` database if
missing, applies any pending migrations, and seeds the example facts iff the
owner has none yet (`MEMORY_AUTOSEED_IF_EMPTY=true`, the compose default).

```bash
# From repo root (or any worktree — compose project name is pinned to `manix`).
docker compose up -d --build memory-server
# → postgres comes up via depends_on, memory-server self-bootstraps:
#   - creates the `memory` database if missing
#   - applies pending migrations
#   - auto-seeds example facts iff the owner has none
#   MCP endpoint at http://localhost:8765/mcp, /healthz unauthed.
```

That's it. Verify with:

```bash
cd apps/memory-server
MEMORY_SERVER_BEARER_TOKEN=dev-token-change-me uv run python scripts/verify.py
```

Stop with `docker compose stop memory-server` (or `docker compose down` for
the full stack).

## Quickstart — direct (no Docker)

Useful when you have a Postgres reachable on `localhost:5432` and want hot
reload while iterating on server code.

```bash
cd apps/memory-server
cp .env.example .env             # adjust MEMORY_DATABASE_URL if needed
uv sync
uv run memory-server             # self-bootstraps, then serves on :8765
```

Manual migrate / seed CLIs are available too:
`uv run memory-server-migrate`, `uv run memory-server-seed`. Both are
idempotent; the server runs them on startup anyway.

## Verify the Step 1 DoD (Inspector-gated, per ADR-0003)

Two paths — pick whichever you prefer. Both must show the tool, the resource,
and a non-empty profile response.

### Path A — MCP Inspector (the gate)

```bash
npx @modelcontextprotocol/inspector
# In the UI:
#   Transport: Streamable HTTP
#   URL:       http://localhost:8765/mcp
#   Auth:      Bearer <MEMORY_SERVER_BEARER_TOKEN>
# Then:
#   1. Connect
#   2. Tools tab → recall_user_facts → Run with no args → expect list of facts
#   3. Resources tab → memory://user/profile → expect the assembled prompt
```

### Path B — bundled smoke test (Python client, same surface)

```bash
# Step 1 + Step 2 (default — requires OPENAI_API_KEY for Step 2 checks)
uv run python scripts/verify.py

# Step 1 only (no OpenAI dependency)
uv run python scripts/verify.py --skip-step2

# Step 1 + Step 2 + Step 6 (also exercises the extractor end-to-end:
# insert → idempotent rerun via cursor advance → conflict supersede)
uv run python scripts/verify.py --step6
```

Outputs a green checklist if the tool, resource, and bearer-auth all behave.
Use this in CI; use Inspector for visual confirmation. `--step6` is the
gating DoD for the background extractor (ADR-0006) — it asserts the
cursor advances (skip_reason `too_few_new_messages` on idempotent rerun),
that the `superseded_by IS NULL` filter hides the loser of a conflict,
and that `recall_user_facts` surfaces the winner.

### Path C — Claude Desktop (bonus, NOT a gate — see ADR-0003)

```jsonc
// ~/Library/Application Support/Claude/claude_desktop_config.json
{
  "mcpServers": {
    "manix-memory": {
      "url": "http://localhost:8765/mcp",
      "headers": { "Authorization": "Bearer <MEMORY_SERVER_BEARER_TOKEN>" }
    }
  }
}
```

Remote HTTP MCP support depends on your Claude.ai plan tier and Desktop
version; if it doesn't attach, that's a follow-up task, not a Step 1 failure.

## Layout

```
apps/memory-server/
├── pyproject.toml
├── Dockerfile
├── .env.example
├── src/memory_server/
│   ├── server.py          # FastMCP + Starlette bearer-auth wrapper
│   ├── tools.py           # @mcp.tool definitions (Step 1, 2, 6)
│   ├── resources.py       # @mcp.resource definitions
│   ├── auth.py            # bearer token → owner_user_id
│   ├── config.py          # env-var loader
│   ├── db.py              # async psycopg pool
│   ├── migrate.py         # tiny migration runner
│   ├── seed.py            # CLI: seed semantic facts
│   ├── embeddings.py      # OpenAI text-embedding-3-small (1536)
│   ├── storage/
│   │   ├── semantic.py    # Tier 2 reads + supersede helpers (Step 6)
│   │   └── episodic.py    # Tier 3 document interactions
│   └── extractor/         # Step 6 — in-process semantic extractor
│       ├── prompts.py     # system prompt + closed JSON-schema
│       ├── llm.py         # OpenAI structured-output call site
│       └── runner.py      # cursor, pre-LLM guards, supersede adjudication
├── migrations/
│   ├── 001_semantic_store.sql
│   ├── 002_document_interactions.sql
│   └── 003_superseded_by.sql      # adds superseded_by + current-truth index
├── scripts/
│   └── verify.py          # Inspector-equivalent smoke test (--step6 gate)
└── tests/
```
