# ADR 0009 — Provider catalog and API keys live in Postgres, encrypted

**Date:** 2026-07-16
**Status:** Accepted
**Classification:** Refactor (overturns a v1.0 locked decision; additive schema, callers rewired)

## Context

v1.0 locked two things about secrets and the model catalog:

1. *"Secrets are env-var refs only. Raw secrets in DB is forbidden."* MCP auth
   was stored as `agent_mcp_servers.auth_secret_ref` — the **name** of an env
   var — and provider API keys lived in `.env` (`ANTHROPIC_API_KEY`, …).
2. The provider/model catalog was a **static list** hard-coded in
   `control_plane/settings.py`, and provider-for-a-model was inferred by
   name-prefix heuristics (`claude*` → anthropic, `gpt-*` → openai, …) scattered
   across `config.py`, `supervisor.py`, and `threads.py`.

Both bit us. The static catalog and the `.env` keys drift from what's actually
runnable; the prefix heuristics are a second source of truth for "what provider
is this model" that has to be kept in sync; and changing a key or model meant
editing `.env` and restarting. The owner asked for a fully DB-driven, model-
agnostic app where keys are entered once and the app is the source of truth.

## Decision

The `models` table is the single source of truth for the provider catalog and
API keys. API keys are **encrypted at rest** with Fernet, keyed by a host-
provisioned `HARNESS_ENCRYPTION_KEY` (see ADR-0010 for why that one value stays
in the environment). MCP auth moves the same way: `auth_secret_ref` is dropped
in favour of `auth_token_encrypted`.

- **`models`**: `(owner_id, provider, model, api_key_encrypted, enabled, is_default)`.
- **`harness.crypto`**: `encrypt`/`decrypt`/`get_fernet` — the only place secrets
  are (de)crypted.
- **`harness.model_registry`**: the **only** place a provider id maps to a
  LangChain `model_provider` string and the only place a model's provider is
  decided — a DB lookup, never a name prefix. Keys are passed **explicitly** to
  `init_chat_model(api_key=…)`, never written into `os.environ`.
- Control plane: `GET/POST/PATCH/DELETE /models`, `PUT /providers/{p}/key`
  (fan-out). Keys are write-only — responses carry `has_key`, never the value.
  `GET /providers` is now derived from `models`.

## Consequences

**Accepted:**
- Raw (encrypted) secrets now live in the DB — the exact thing v1.0 forbade.
  Mitigated by Fernet-at-rest: a DB dump without `HARNESS_ENCRYPTION_KEY` yields
  nothing. Key rotation / envelope encryption is deferred (DEFERRED.md).
- A DB round-trip (cached 60s) to resolve a model instead of a string prefix.

**Gained:**
- One source of truth; the app is model-agnostic (add any provider/model via
  the UI or setup.sh, no code change).
- Keys change at runtime with no restart; keys never appear in the UI or logs.
- No provider-prefix heuristics anywhere.

## Alternatives considered

- **Plaintext keys in DB.** Simpler, but a DB dump leaks every key. Rejected;
  the owner chose encryption.
- **Keep env-var refs.** Impossible once `.env` is removed (ADR-0010) and the
  requirement is "enter the key once, stored in the DB."
- **Mutate `os.environ` with the decrypted key** so LangChain picks it up
  implicitly. Rejected: process-global, racy under async, leaks into
  subprocesses/traces. Explicit `api_key=` is cleaner and testable.

## Reversal conditions

- A managed secret backend (Vault/Doppler/SOPS) is adopted — then
  `api_key_encrypted` / `auth_token_encrypted` become backend refs and
  `harness.crypto` gains a pluggable resolver (see DEFERRED.md "pluggable
  secret backend", now re-scoped around this table).
