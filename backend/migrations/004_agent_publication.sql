-- 004_agent_publication.sql — draft/publish lifecycle + routing profile

ALTER TABLE agent_configs
    ADD COLUMN IF NOT EXISTS publication_state TEXT NOT NULL DEFAULT 'published',
    ADD COLUMN IF NOT EXISTS published_version INTEGER NOT NULL DEFAULT 1,
    ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS routing_profile JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE agent_configs
    DROP CONSTRAINT IF EXISTS agent_configs_publication_state_check;

ALTER TABLE agent_configs
    ADD CONSTRAINT agent_configs_publication_state_check
    CHECK (publication_state IN ('draft', 'published'));

-- Existing agents were already live before publication existed. Preserve that
-- behavior; newly-created agents are inserted as drafts by the control plane.
UPDATE agent_configs
SET publication_state = 'published',
    published_version = GREATEST(version, 1),
    published_at = COALESCE(published_at, updated_at)
WHERE published_at IS NULL OR publication_state IS NULL;

-- The seeded prompt predates Router-Plan-Dispatch and instructs the current
-- router to call transfer_to_* tools that no longer exist.
UPDATE user_supervisor_settings
SET routing_prompt = ''
WHERE routing_prompt LIKE '%transfer_to_%';

CREATE INDEX IF NOT EXISTS agent_configs_published_idx
    ON agent_configs (owner_id, publication_state)
    WHERE subagent_enabled AND publication_state = 'published';
