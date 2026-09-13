-- =============================================================================
-- 008_agent_reasoning.sql — per-agent extended thinking (ADR-0015)
--
-- Reasoning is off for every agent until asked for, and deliberately so: most
-- catalog models cannot produce it at all, and on those that can it costs
-- latency and tokens on every call. So `reasoning_enabled` defaults FALSE and
-- existing rows are unaffected.
--
-- `reasoning_budget` is the provider's thinking token budget (Anthropic's
-- `budget_tokens`). NULL means "enabled, provider default" — distinct from 0,
-- which no provider accepts. It is only read when `reasoning_enabled`.
--
-- Additive only. `agent_configs.version` bumps on PATCH like any other field,
-- so the lock-config-per-thread rule needs no change.
-- =============================================================================

ALTER TABLE agent_configs ADD COLUMN IF NOT EXISTS reasoning_enabled BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE agent_configs ADD COLUMN IF NOT EXISTS reasoning_budget  INTEGER;
