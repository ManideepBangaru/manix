-- =============================================================================
-- 005_skills_in_db.sql — skills storage moves DB-only (ADR-0011)
--
-- SKILL.md body + text asset files become DB rows. The data/skills folder,
-- HARNESS_SKILLS_ROOT, folder_path column, and the docker volume mount all
-- retire. Existing installs are backfilled once at boot by
-- harness.skill_import.import_legacy_skill_folders (SQL cannot read the FS).
-- This overturns the v1.0 "filesystem is source of truth" lock — per ADR-0011.
-- =============================================================================

-- Body of SKILL.md (sans frontmatter). DEFAULT '' so the boot-time backfill
-- can detect "not yet imported" rows (body = '').
ALTER TABLE skills ADD COLUMN IF NOT EXISTS body TEXT NOT NULL DEFAULT '';

-- Asset files that used to live alongside SKILL.md (references/, scripts/, …).
-- Text-only, matching the deepagent virtual filesystem (binary deferred —
-- see DEFERRED.md).
CREATE TABLE IF NOT EXISTS skill_assets (
    skill_id    UUID NOT NULL REFERENCES skills(id) ON DELETE CASCADE,
    path        TEXT NOT NULL,          -- relative path, e.g. 'references/canon.md'
    content     TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (skill_id, path)
);

DROP TRIGGER IF EXISTS skill_assets_touch ON skill_assets;
CREATE TRIGGER skill_assets_touch
    BEFORE UPDATE ON skill_assets
    FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

-- folder_path is derivable (<root>/<owner>/<id>) and never used by the
-- frontend; the boot-time backfill computes it itself, so drop it now.
ALTER TABLE skills DROP COLUMN IF EXISTS folder_path;
