-- =============================================================================
-- 006_model_deployment.sql — Ollama local/cloud deployment on the model catalog
--
-- Ollama models can run against the host's local daemon OR a remote/cloud
-- Ollama-compatible endpoint. `deployment` records which; `base_url` holds the
-- endpoint for the cloud/custom case (NULL → the app_settings ollama URL for
-- local, or OLLAMA_CLOUD_DEFAULT_URL for a blank cloud entry). Both are NULL
-- for the fixed-API providers (anthropic/openai/google). `base_url` is not a
-- secret, so it is stored plaintext (unlike api_key_encrypted).
-- =============================================================================

ALTER TABLE models ADD COLUMN IF NOT EXISTS deployment TEXT;  -- 'local' | 'cloud' (Ollama)
ALTER TABLE models ADD COLUMN IF NOT EXISTS base_url   TEXT;  -- cloud / custom endpoint
