# memory-server

Standalone MCP server that owns the Personal Agent Harness's long-term memory
(Tiers 2–4 of [docs/plans/memory-architecture-plan.md](../../docs/plans/memory-architecture-plan.md)).
Runs as its own process and speaks the
[Streamable HTTP MCP transport](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports#streamable-http);
any MCP-speaking client can use it — the harness, Claude Desktop, MCP
Inspector, future LLM frontends. See
[ADR-0001](../../docs/adr/0001-memory-as-standalone-mcp-server.md) for why
this is a separate app.

**Step 1 surface** — the only surface this folder ships today:

- Tool `recall_user_facts(scope?, agent_id?)` — returns facts for the
  authenticated owner, filtered by the namespace tuple.
- Resource `memory://user/profile` — assembled user-global semantic facts
  as a prompt block, ready to attach in Claude Desktop or any
  resource-capable MCP client.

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
uv run python scripts/verify.py
```

Outputs a green checklist if the tool, resource, and bearer-auth all behave.
Use this in CI; use Inspector for visual confirmation.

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
│   ├── tools.py           # @mcp.tool definitions
│   ├── resources.py       # @mcp.resource definitions
│   ├── auth.py            # bearer token → owner_user_id
│   ├── config.py          # env-var loader
│   ├── db.py              # async psycopg pool
│   ├── migrate.py         # tiny migration runner
│   ├── seed.py            # CLI: seed semantic facts
│   └── storage/
│       └── semantic.py    # Tier 2 reads
├── migrations/
│   └── 001_semantic_store.sql
├── scripts/
│   └── verify.py          # Inspector-equivalent smoke test
└── tests/
```
