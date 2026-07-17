-- =============================================================================
-- 003_ask_user.sql — per-agent ask_user_enabled flag (v1.6)
--
-- Adds the column that gates whether a subagent gets the `ask_user` builtin
-- tool — see ADR-0007 (docs/adr/0007-ask-user-hitl-via-builtin-tool.md).
--
-- Default TRUE so every newly-created agent inherits the question-asking
-- strategy and stays "intelligent enough to decide whether to ask or not"
-- via the instruction block in backend/src/harness/tools/ask_user.py.
-- Opt out per-agent for fact-lookup style flows that must always answer
-- immediately.
--
-- Mutations on this column bump agent_configs.version via the existing
-- update_agent path; the lock-config-per-thread snapshot logic treats it
-- as behaviour-affecting (consistent with require_tool_approval).
-- =============================================================================

ALTER TABLE agent_configs
    ADD COLUMN IF NOT EXISTS ask_user_enabled BOOLEAN NOT NULL DEFAULT TRUE;
