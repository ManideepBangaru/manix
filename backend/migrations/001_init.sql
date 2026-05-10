-- =============================================================================
-- 001_init.sql — initial schema for Personal Agent Harness v1.0
--
-- Conventions:
--   - All business-data tables carry owner_id (multi-tenant from day one)
--   - subscriptions exists but stays empty in v1
--   - LangGraph-managed tables (checkpoints, threads, runs, …) are created
--     separately by PostgresSaver.setup() — do NOT recreate them here.
-- =============================================================================

-- Extensions ----------------------------------------------------------------
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- Enums ---------------------------------------------------------------------
DO $$ BEGIN
    CREATE TYPE agent_kind AS ENUM ('subagent');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE agent_visibility AS ENUM ('private', 'unlisted', 'public');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE skill_load_mode AS ENUM ('always', 'discoverable');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

-- Users ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id          TEXT PRIMARY KEY,
    email       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Per-user supervisor settings ---------------------------------------------
CREATE TABLE IF NOT EXISTS user_supervisor_settings (
    user_id          TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    supervisor_model TEXT NOT NULL DEFAULT 'claude-haiku-4-5-20251001',
    routing_prompt   TEXT NOT NULL,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Agent configs ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_configs (
    id                     UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    owner_id               TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name                   TEXT NOT NULL,
    description            TEXT NOT NULL DEFAULT '',
    agent_kind             agent_kind NOT NULL DEFAULT 'subagent',
    provider               TEXT NOT NULL,           -- 'anthropic' | 'openai' | 'google' | 'ollama'
    model                  TEXT NOT NULL,
    model_params           JSONB NOT NULL DEFAULT '{}'::jsonb,
    system_prompt          TEXT NOT NULL DEFAULT '',
    visibility             agent_visibility NOT NULL DEFAULT 'private',
    require_tool_approval  BOOLEAN NOT NULL DEFAULT FALSE,
    subagent_enabled       BOOLEAN NOT NULL DEFAULT TRUE,
    version                INTEGER NOT NULL DEFAULT 1,
    created_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at             TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (owner_id, name)
);

CREATE INDEX IF NOT EXISTS agent_configs_owner_idx
    ON agent_configs (owner_id) WHERE subagent_enabled;

-- Skills (filesystem is source of truth; this is the index) ----------------
CREATE TABLE IF NOT EXISTS skills (
    id           UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    owner_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name         TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    version      TEXT NOT NULL DEFAULT '1.0.0',
    folder_path  TEXT NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (owner_id, name)
);

CREATE TABLE IF NOT EXISTS agent_skills (
    agent_id   UUID NOT NULL REFERENCES agent_configs(id) ON DELETE CASCADE,
    skill_id   UUID NOT NULL REFERENCES skills(id) ON DELETE CASCADE,
    load_mode  skill_load_mode NOT NULL DEFAULT 'always',
    PRIMARY KEY (agent_id, skill_id)
);

-- MCP servers attached to an agent -----------------------------------------
CREATE TABLE IF NOT EXISTS agent_mcp_servers (
    id                UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    agent_id          UUID NOT NULL REFERENCES agent_configs(id) ON DELETE CASCADE,
    name              TEXT NOT NULL,
    url               TEXT NOT NULL,
    auth_secret_ref   TEXT,                     -- env var name, NEVER raw secret
    enabled           BOOLEAN NOT NULL DEFAULT TRUE,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (agent_id, name)
);

-- Builtin tools attached to an agent ---------------------------------------
CREATE TABLE IF NOT EXISTS agent_builtin_tools (
    agent_id    UUID NOT NULL REFERENCES agent_configs(id) ON DELETE CASCADE,
    tool_name   TEXT NOT NULL,
    config      JSONB NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (agent_id, tool_name)
);

-- Subscriptions (forward-compat; empty in v1) ------------------------------
CREATE TABLE IF NOT EXISTS subscriptions (
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    agent_id    UUID NOT NULL REFERENCES agent_configs(id) ON DELETE CASCADE,
    tier        TEXT NOT NULL DEFAULT 'free',
    started_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    ended_at    TIMESTAMPTZ,
    PRIMARY KEY (user_id, agent_id)
);

-- updated_at triggers -------------------------------------------------------
CREATE OR REPLACE FUNCTION touch_updated_at()
RETURNS TRIGGER AS $$
BEGIN NEW.updated_at = NOW(); RETURN NEW; END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS user_supervisor_settings_touch ON user_supervisor_settings;
CREATE TRIGGER user_supervisor_settings_touch
    BEFORE UPDATE ON user_supervisor_settings
    FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

DROP TRIGGER IF EXISTS agent_configs_touch ON agent_configs;
CREATE TRIGGER agent_configs_touch
    BEFORE UPDATE ON agent_configs
    FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

DROP TRIGGER IF EXISTS skills_touch ON skills;
CREATE TRIGGER skills_touch
    BEFORE UPDATE ON skills
    FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

-- =============================================================================
-- Seed data — solo mode
-- =============================================================================

INSERT INTO users (id, email)
VALUES ('me', NULL)
ON CONFLICT (id) DO NOTHING;

INSERT INTO user_supervisor_settings (user_id, supervisor_model, routing_prompt)
VALUES (
    'me',
    'claude-haiku-4-5-20251001',
    $ROUTING$You are the routing supervisor for a personal agent harness. You do not answer the user directly. Your only job is to delegate work to the user's specialised subagents by calling the appropriate transfer_to_<name> tool(s).

Rules:
- Inspect the user's message. Identify which subagent(s) are best suited.
- If the request has independent parts, call multiple transfer_to_<name> tools in a SINGLE response (parallel).
- If a later part depends on the result of an earlier part, call them across turns (sequential): one tool, observe its result, then call the next.
- Pass each subagent a clear, self-contained task string. Do not assume the subagent has the conversation context — restate what it needs.
- After the subagent(s) return, relay their output to the user verbatim. Do NOT summarise, paraphrase, restate, or add a wrapper sentence — the subagent already produced the final answer. If exactly one subagent ran, output its tool result content as-is and nothing else. If multiple ran, output each one's result under a short heading naming the subagent, otherwise unchanged.
- If no subagent fits, say so plainly and suggest creating one.

Examples:
- "Recommend a movie and what should I eat for dinner" → call transfer_to_movie-recommender and transfer_to_meal-planner in parallel.
- "Plan my workout based on the diet you suggested" → call transfer_to_meal-planner first, then transfer_to_workout-planner with that result baked into the task.
$ROUTING$
)
ON CONFLICT (user_id) DO NOTHING;
