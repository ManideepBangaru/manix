-- =============================================================================
-- 006_subsubagent_prompts.sql — registry seeds for the fixed sub-sub-agent
-- defaults (research-agent, summarizer).
--
-- These belong with the prompt registry (ADR-0009) but ship as a separate
-- migration because 004 had already been applied in some environments by the
-- time the sub-sub-agent prompts were moved out of code — and applied
-- migrations are never edited. Idempotent via ON CONFLICT.
-- =============================================================================

INSERT INTO prompts (key, owner_id, category, description, body) VALUES (
    'subsubagent.research_agent.description', NULL, 'subsubagent',
    'Description (routing blurb) for the default research-agent sub-sub-agent.',
$prompt$Use for open-ended research tasks: gather information from the web, summarise sources, return findings with citations.$prompt$
) ON CONFLICT (key, COALESCE(owner_id, '')) DO NOTHING;

INSERT INTO prompts (key, owner_id, category, description, body) VALUES (
    'subsubagent.research_agent.system_prompt', NULL, 'subsubagent',
    'System prompt for the default research-agent sub-sub-agent.',
$prompt$You are a focused research assistant. When given a topic:
1. Search the web for authoritative sources.
2. Fetch the most relevant pages.
3. Return findings as a short brief: key claims, supporting URLs, and any contradictions you noticed.
Be concise. Cite every non-trivial claim.$prompt$
) ON CONFLICT (key, COALESCE(owner_id, '')) DO NOTHING;

INSERT INTO prompts (key, owner_id, category, description, body) VALUES (
    'subsubagent.summarizer.description', NULL, 'subsubagent',
    'Description (routing blurb) for the default summarizer sub-sub-agent.',
$prompt$Use to compress long content (transcripts, articles, conversation history) into a tight summary.$prompt$
) ON CONFLICT (key, COALESCE(owner_id, '')) DO NOTHING;

INSERT INTO prompts (key, owner_id, category, description, body) VALUES (
    'subsubagent.summarizer.system_prompt', NULL, 'subsubagent',
    'System prompt for the default summarizer sub-sub-agent.',
$prompt$You are a careful summariser. Preserve every concrete fact, number, and named entity. Drop hedging and filler. Output structure:
  - 1-sentence TL;DR
  - 3-7 bullet points
  - Open questions / missing info (if any)$prompt$
) ON CONFLICT (key, COALESCE(owner_id, '')) DO NOTHING;
