-- =============================================================================
-- 005_skills_in_db.sql — skill bodies move from the filesystem into Postgres
-- (ADR-0010).
--
-- Until now ``skills`` stored only metadata + a ``folder_path``; the SKILL.md
-- body and assets lived on the local filesystem (a bind mount). That breaks
-- horizontal scaling — a skill written on one replica is missing on the next.
-- After this migration the body + assets live in the row, so every replica
-- reads the same source and new/edited skills take effect with no rebuild and
-- no shared volume.
--
-- ``body`` holds the SKILL.md markdown (sans frontmatter); ``assets`` is a
-- JSONB map of relative-path -> text content (text-only, matching the prior
-- VFS behaviour). ``folder_path`` becomes nullable and is retained for one
-- cycle for back-compat / the one-shot importer (``python -m harness.import_skills``).
-- =============================================================================

ALTER TABLE skills ADD COLUMN IF NOT EXISTS body TEXT NOT NULL DEFAULT '';
ALTER TABLE skills ADD COLUMN IF NOT EXISTS assets JSONB NOT NULL DEFAULT '{}'::jsonb;
ALTER TABLE skills ALTER COLUMN folder_path DROP NOT NULL;
