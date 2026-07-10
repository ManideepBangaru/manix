-- 007_clarification_modes.sql — configurable Ask-User cadence per agent

ALTER TABLE agent_configs
    ADD COLUMN IF NOT EXISTS clarification_mode TEXT NOT NULL DEFAULT 'when_needed';

ALTER TABLE agent_configs
    DROP CONSTRAINT IF EXISTS agent_configs_clarification_mode_check;

ALTER TABLE agent_configs
    ADD CONSTRAINT agent_configs_clarification_mode_check
    CHECK (clarification_mode IN ('off', 'when_needed', 'calibration_first', 'always_confirm'));

INSERT INTO prompt_templates (key, content) VALUES
('subagent_calibration_first_policy', $template$
## Calibration-first mode

This agent owns a profile, preference, onboarding, or setup flow. When the
user asks to refresh, reset, update, retune, relearn, calibrate, or establish
that profile, call `ask_user` before producing recommendations or taking the
next domain action. Use the answers as the current source of truth.
$template$),
('subagent_always_confirm_policy', $template$
## Confirmation-first mode

Before a consequential domain decision that materially changes what the user
receives, call `ask_user` to confirm the relevant choice. Do not use this for
ordinary reversible drafting or information already supplied by the user.
$template$)
ON CONFLICT (key) DO NOTHING;

INSERT INTO prompt_template_versions (key, version, content)
SELECT key, version, content
FROM prompt_templates
WHERE key IN ('subagent_calibration_first_policy', 'subagent_always_confirm_policy')
ON CONFLICT (key, version) DO NOTHING;

UPDATE agent_configs
SET clarification_mode = 'calibration_first', version = version + 1,
    publication_state = 'draft'
WHERE owner_id = 'me' AND name = 'movie-recommender-agent'
  AND clarification_mode = 'when_needed';
