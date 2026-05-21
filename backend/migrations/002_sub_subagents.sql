-- =============================================================================
-- 002_sub_subagents.sql — user-configurable sub-sub-agents (v1.5)
--
-- Lets a user attach domain-specific deepagent helpers (e.g. "letterboxd-scraper"
-- on movie-recommender) on top of the fixed defaults (research-agent, summarizer
-- in tools/defaults.py). Tool names reference harness.tools.builtin.REGISTRY;
-- unknown names are skipped at compile time by resolve_builtin_tools.
--
-- Mutations on this table bump the parent agent_configs.version so the
-- lock-config-per-thread snapshot logic treats sub-sub-agent edits as
-- behaviour-affecting (consistent with how agent_skills/agent_mcp_servers
-- mutations already trigger version bumps).
-- =============================================================================

CREATE TABLE IF NOT EXISTS agent_sub_subagents (
    agent_id      UUID NOT NULL REFERENCES agent_configs(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    description   TEXT NOT NULL,
    system_prompt TEXT NOT NULL,
    tools         JSONB NOT NULL DEFAULT '[]'::jsonb,   -- list[str], names from builtin.REGISTRY
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (agent_id, name)
);

CREATE INDEX IF NOT EXISTS agent_sub_subagents_agent_idx
    ON agent_sub_subagents (agent_id);

DROP TRIGGER IF EXISTS agent_sub_subagents_touch ON agent_sub_subagents;
CREATE TRIGGER agent_sub_subagents_touch
    BEFORE UPDATE ON agent_sub_subagents
    FOR EACH ROW EXECUTE FUNCTION touch_updated_at();
