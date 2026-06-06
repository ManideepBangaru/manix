# ADR-0010 — Skill bodies live in Postgres (not the filesystem)

**Status:** Accepted — 2026-06-07
**Supersedes:** the "filesystem is the source of truth for skills" design
(original v1.0 skill storage).

## Context

Skill bodies (`SKILL.md` + assets) lived on the local filesystem under
`backend/data/skills/<owner>/<skill_id>/`; the `skills` table stored only
metadata + a `folder_path`. The bodies were not baked into the image (excluded
by `.dockerignore`, served via a docker-compose bind mount), so editing a skill
needed no rebuild on a single host.

Two problems:

1. **Multi-replica breakage.** A skill written on one backend replica is absent
   on another (`FileNotFoundError` at build time). The bind mount only saves a
   single-host setup; true horizontal scaling fails.
2. **Operational coupling.** The runtime depended on a shared writable volume —
   an assumption that fights the "additive, cloud-ready" posture.

## Decision

Move skill bodies into Postgres. `skills` gains `body TEXT` and `assets JSONB`
(relative-path → text content, matching the prior text-only VFS behaviour).
Postgres is the single source of truth; there is no filesystem dependency.

- **Load path:** `subagent_factory._load_agent_full` JOINs `skills` and returns
  body + assets alongside the agent config — one query, no disk read.
  `skill_loader` is now a pure renderer (`build_skill_bundle` takes already-
  loaded skills).
- **Write path:** `create_skill` / `update_skill` write `body`/`assets` columns
  directly; `delete_skill` removes the row.
- **Migration:** `005_skills_in_db.sql` adds the columns and makes
  `folder_path` nullable. A one-shot `python -m harness.import_skills` backfills
  the existing on-disk skills into the rows (SQL can't read the FS).
- **Infra:** the docker-compose skills bind mount and the `.dockerignore`
  skills rules are removed.

## Bug fixed in the same change

`delete_skill` previously skipped cache invalidation, so a deleted skill could
linger in a compiled-graph cache and then crash on rebuild. Delete now bumps
the attached agents' versions and busts their caches, exactly like update.

## Consequences

- New/edited skills are immediately available to every replica with no rebuild
  and no shared volume.
- `backend/data/skills/` is retained only as the importer's source until the
  one-shot import has run; it is no longer load-bearing.
- Asset storage stays text-only (binary assets are skipped), unchanged from v1.
