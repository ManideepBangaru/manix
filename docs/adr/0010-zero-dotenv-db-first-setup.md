# ADR 0010 — Zero-dotenv boot: DB-first setup + generated compose override

**Date:** 2026-07-16
**Status:** Accepted
**Classification:** Refactor (removes `.env`; rewrites setup.sh + config loading)

> **Amendment (2026-07-16, v1.9):** `setup.sh` no longer prompts for a provider,
> model, or provider API key, and no longer calls `setup_cli apply` to write the
> catalog. It now only provisions the DB (create all tables) and collects the two
> boot-only secrets that can't come from the DB — the **LangSmith key** (the
> langgraph-api runtime reads it from env at boot, before the frontend exists, so
> it stays the sole interactive prompt) and an optional memory-embeddings key.
> **All model/provider/API-key configuration is done in the app** (Settings →
> Models & keys, with a live-ping Test before save), and the `models` catalog is
> hard-enforced for agent/supervisor model choices. `harness.setup_cli` remains
> as a scripted path but is not invoked by `setup.sh`.

## Context

Configuration used to be triangulated across three drifting sources: a `.env`
file written by `setup.sh`, provider-prefix heuristics in code, and a static
catalog (see ADR-0009). The owner asked that **nothing** come from `.env` — the
app should be file-agnostic, provisioned entirely through `setup.sh` into the
database, and boot fully configured.

Most config genuinely can move to Postgres (ADR-0009 for keys/models;
`app_settings` for owner id, ollama url, memory url, autoseed flags). But a
small set of values physically cannot:

- **`DATABASE_URL` / `DATABASE_URI`** — needed to reach the DB in the first place.
- **`LANGSMITH_API_KEY` / `LANGSMITH_TRACING` / `LANGSMITH_PROJECT`** — the
  licensed LangGraph production runtime reads these at boot, before our code runs.
- **`HARNESS_ENCRYPTION_KEY`** — it's what decrypts the DB; it can't live in the
  thing it decrypts.
- **Memory-server boot values** (`MEMORY_DATABASE_URL`, `MEMORY_SERVER_BEARER_TOKEN`,
  `OPENAI_API_KEY` for embeddings) — the memory server is a separate process.

## Decision

No `.env`. `config.py` drops `load_dotenv()` and shrinks `Settings` to the
boot-only values above. Everything else is read from `app_settings` via
`harness.app_config` (async `load_app_config()` cached 60s + primed in the
lifespan; sync `current_app_config()` for hot paths).

The boot-only secrets are injected via a **setup.sh-generated, gitignored
`docker-compose.override.yml`**. `setup.sh` inverts its flow:

1. Generate (or reuse) `HARNESS_ENCRYPTION_KEY` + the memory bearer token; write
   the override.
2. Provision the DB **first**: build backend, start Postgres, ensure the
   `memory` DB, run migrations (`docker compose run --entrypoint python backend
   -m harness.migrate`).
3. Prompt for provider + key (verified live, held in memory — never written to
   disk), supervisor model, LangSmith key, optional embeddings key.
4. Write config into Postgres via `python -m harness.setup_cli apply` (JSON on
   stdin; keys encrypted there).
5. `docker compose up --build --wait`.

Re-runs reuse the existing encryption key (so already-encrypted rows stay
decryptable) and are idempotent upserts.

## Consequences

**Accepted:**
- A missing override means the app isn't set up — the runtime fails loudly (no
  `LANGSMITH_API_KEY`), which is the intended "run scripts/setup.sh" signal.
- Native `langgraph dev` (no compose) must export `HARNESS_ENCRYPTION_KEY`,
  `DATABASE_URL`, and `LANGSMITH_API_KEY` in the shell — documented in README.
- Existing installs upgrade by re-running `./scripts/setup.sh` (no automated
  `.env` → DB migration; `.env` is deleted).

**Gained:**
- One provisioning path; the app boots fully configured or not at all.
- Config (models, keys, prompts, skills) changes at runtime with no `.env` edit
  or restart.

## Alternatives considered

- **A wizard that accepts keys in the browser.** Rejected — in-app key entry
  during first-run conflicts with keeping the encryption boundary server-side,
  and the DB-first CLI is simpler and scriptable.
- **Keep a minimal `.env`.** The owner explicitly wanted zero file dependency;
  the compose override carries only what the runtime reads at boot.

## Reversal conditions

- Cloud deploy on a platform with a real secrets manager — the override is
  replaced by the platform's env/secret injection; the same variables apply.
