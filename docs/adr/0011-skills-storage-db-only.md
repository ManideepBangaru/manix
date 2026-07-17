# ADR 0011 — Skills storage is DB-only

**Date:** 2026-07-16
**Status:** Accepted
**Classification:** Refactor (overturns a v1.0 locked decision; additive schema + one-time backfill)

## Context

v1.0 locked *"skills: the filesystem is the source of truth."* A skill was a
folder under `backend/data/skills/<owner_id>/<skill_id>/` (a `SKILL.md` plus
asset files); the `skills` DB row was just an index carrying `folder_path`.
The rationale was version-controllability and IDE-editability.

That rationale weakened over time. Prompts already live in the DB
(`agent_configs.system_prompt`, `user_supervisor_settings.routing_prompt`,
`agent_sub_subagents.system_prompt`), the Monaco skill editor already edits
`SKILL.md` through the API (not the IDE), and the folder needs a docker volume
mount that a second replica or an ephemeral cloud filesystem can't share
(DEFERRED.md "Horizontal Scale → skills storage"). The owner asked for skills to
live in the DB alongside everything else, so config is one thing to back up.

## Decision

Skills are DB-only. Migration 005 adds `skills.body TEXT` and a `skill_assets`
table (`skill_id, path, content`, text-only), and drops `skills.folder_path`.

- `skill_loader` becomes a DB reader: `fetch_skill` / `fetch_skills_for_agent`
  plus a **pure** `build_skill_bundle(assignments)` (no I/O) that the subagent
  factory feeds from its already-open connection.
- `/skills` CRUD reads/writes body + assets as rows. PATCH without `assets`
  leaves existing assets untouched (body-only editor saves); `{}` clears them; a
  map replaces them. Lock-config-per-thread is preserved — a skill edit still
  bumps every attaching agent's version.
- A one-time boot backfill (`harness.skill_import`) imports any pre-005 folder
  content into the new rows (SQL can't read the filesystem). It runs in the
  lifespan after migrations, is idempotent (only touches rows whose `body` is
  still `''`), and never fails the boot.

## Consequences

**Accepted:**
- Loses IDE-editability and "survives DB resets" — mitigated by the Monaco
  editor and `pg_dump`. Skills are now part of the same backup surface as agents.
- Text-only assets (matching the deepagent VFS, which is text-only). Binary
  assets are deferred (DEFERRED.md).
- One transitional risk: `backend/.dockerignore` keeps skill folders out of the
  image, so a read-only volume mount is retained for exactly one boot so the
  in-container backfill can see legacy folders. The mount + `HARNESS_SKILLS_ROOT`
  are removed in a follow-up (DEFERRED.md).

**Gained:**
- One source of truth; no volume mount; multi-replica-safe (supersedes the
  DEFERRED.md "skills → object storage" entry — the DB solves it).

## Alternatives considered

- **DB source of truth + on-disk cache.** Keeps file-based debugging but adds
  sync complexity for no current benefit in solo mode. Rejected.
- **Object storage (S3/R2).** The DEFERRED.md multi-replica plan. Heavier than
  needed; the DB already gives shared, transactional, backed-up storage.

## Reversal conditions

- Skills grow large binary assets or a real need for filesystem/IDE editing
  returns — reintroduce a `SkillStore` interface (the deferred object-storage
  plan) with the DB impl as one backend.
