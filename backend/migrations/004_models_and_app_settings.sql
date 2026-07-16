-- =============================================================================
-- 004_models_and_app_settings.sql — DB-first configuration (ADR-0009, ADR-0010)
--
-- Moves the provider catalog + API keys and general app config out of `.env`
-- and into Postgres. API keys are stored as Fernet tokens encrypted with the
-- host-provisioned HARNESS_ENCRYPTION_KEY (see harness.crypto). This overturns
-- the v1.0 "secrets are env-var refs only" lock — intentionally, per ADR-0009.
-- =============================================================================

-- Models: source of truth for the provider catalog + API keys ---------------
-- One row per (owner, provider, model). api_key_encrypted is a Fernet token;
-- NULL for keyless providers (ollama). enabled gates whether the model shows
-- up in the catalog / is selectable. is_default marks the install-time pick
-- used to pre-select the provider/model in the agent form.
CREATE TABLE IF NOT EXISTS models (
    id                 UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    owner_id           TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    provider           TEXT NOT NULL,       -- 'anthropic' | 'openai' | 'google' | 'ollama'
    model              TEXT NOT NULL,
    api_key_encrypted  TEXT,                -- Fernet token; NULL for keyless (ollama)
    enabled            BOOLEAN NOT NULL DEFAULT TRUE,
    is_default         BOOLEAN NOT NULL DEFAULT FALSE,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (owner_id, provider, model)
);

-- At most one default model per owner.
CREATE UNIQUE INDEX IF NOT EXISTS models_one_default_per_owner
    ON models (owner_id) WHERE is_default;

DROP TRIGGER IF EXISTS models_touch ON models;
CREATE TRIGGER models_touch
    BEFORE UPDATE ON models
    FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

-- App settings: global key-value app config (solo mode; owner_id is a key) ---
-- Encrypted values (is_encrypted = TRUE) hold a Fernet token in `value`.
CREATE TABLE IF NOT EXISTS app_settings (
    key           TEXT PRIMARY KEY,
    value         TEXT NOT NULL,
    is_encrypted  BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

DROP TRIGGER IF EXISTS app_settings_touch ON app_settings;
CREATE TRIGGER app_settings_touch
    BEFORE UPDATE ON app_settings
    FOR EACH ROW EXECUTE FUNCTION touch_updated_at();

INSERT INTO app_settings (key, value) VALUES
    ('owner_id', 'me'),
    ('ollama_base_url', 'http://host.docker.internal:11434'),
    ('memory_server_url', 'http://memory-server:8765/mcp'),
    ('autoseed_agent', 'true'),
    ('autoseed_skill', 'true')
ON CONFLICT (key) DO NOTHING;

-- MCP secrets: encrypted token in DB replaces the env-var-name reference. -----
-- With no .env, an env-var name is dead weight. Store the token encrypted,
-- consistent with the models table (ADR-0009). The old column only ever held
-- an env var NAME (never a secret), so dropping it loses no secret material.
ALTER TABLE agent_mcp_servers ADD COLUMN IF NOT EXISTS auth_token_encrypted TEXT;
ALTER TABLE agent_mcp_servers DROP COLUMN IF EXISTS auth_secret_ref;
