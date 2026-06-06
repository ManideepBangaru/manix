# ADR-0009 — All agent-shaping prompts live in Postgres (prompt registry)

**Status:** Accepted — 2026-06-07
**Supersedes the hardcoded-prompt parts of:** the v1.0 router/chitchat design.

## Context

The owner's requirement: *no prompt should be hardcoded in code*, and editing a
prompt must take effect immediately with no docker rebuild.

Most agent text was already DB-backed (`agent_configs.system_prompt`,
sub-sub-agent prompts, `user_supervisor_settings.routing_prompt` as an *append*).
But several user-facing prompts were trapped as Python constants and required a
code change + image rebuild to alter:

- `router_prompt._BASE_PROMPT` — the core routing rules + few-shot examples
- `router_prompt.CHITCHAT_SYSTEM_PROMPT` — the supervisor's direct-reply prompt
- `threads._TITLE_SYSTEM` — thread auto-title prompt
- `ask_user.INSTRUCTION_BLOCK` + the `ask_user` tool description
- builtin tool descriptions (`web_search` / `python_exec` / `http_get`)
- the router structured-output field descriptions (`PlanLLM` / `TaskSpecLLM`)

## Decision

Introduce a **prompt registry**: a single `prompts` table (Postgres) that is the
sole source of truth for every agent-shaping string. Running Python reads
prompts only through `harness.prompt_registry.get_prompt(key, owner_id)` — **no
prompt text remains in `.py`.**

- **Seeding:** the default text lives in `migrations/004_prompt_registry.sql` as
  rows with `owner_id = NULL` (global defaults). The migration is data, not
  executed code — so the "no prompt in code" rule holds in the strictest sense.
- **Overrides:** a per-owner row (`owner_id = '<user>'`) overrides the global of
  the same `key`. Multi-tenant from day one; solo mode just uses `me`.
- **Structured-output descriptions:** `router_prompt.build_plan_schema()` builds
  the `PlanLLM` schema at supervisor-build time with descriptions stitched in
  from the registry (`schema.*` keys). Field *types* stay in code; field
  *descriptions* (prompt text) come from the DB.
- **Editing UI:** `GET/PATCH/DELETE /prompts[/{key}]` expose the resolved view
  and let the owner save/revert overrides from `/settings`.

### Scope boundary

The registry covers **system/instruction/tool-description text and the router
structured-output field descriptions** — the text someone would tune. It does
**not** cover argument-schema field descriptions on tool inputs (e.g.
`_AskUserArgs`, `_WebSearchArgs`), which are part of the typed tool *contract*
and stay co-located with their validation constants. The admin-form catalog
blurb (`BuiltinSpec.description`) is UI metadata, not an LLM prompt, and also
stays in code.

## Propagation / cache invalidation

- `get_prompt` caches per `(key, owner)` with a short TTL; `invalidate_prompt`
  busts it on write.
- `PATCH /prompts/{key}` additionally busts the graph caches the key feeds:
  `supervisor.*` / `schema.*` → `invalidate_supervisor`; `tool.*` → every owned
  subagent. So edits land on the **next turn** with no rebuild.
- Cross-process instant invalidation (LISTEN/NOTIFY) is deferred — see
  `DEFERRED.md`. Correctness across replicas already holds via the existing
  version-check-on-read for agents and the supervisor `updated_at` stamp; the
  prompt cache TTL is the multi-replica fallback for keys with no version bump.

## Consequences

- Any prompt is editable at runtime from the admin UI; zero rebuilds.
- New prompts must be seeded via migration + mapped to a stable `key`.
- A missing seed is a hard error (`LookupError`) — surfaced loudly, not masked
  by a silent in-code fallback (consistent with "no prompt text in code").
