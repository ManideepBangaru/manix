-- =============================================================================
-- 003_superseded_by.sql — Step 6 conflict policy column on Tier 2 facts.
--
-- Plan §5 Step 6 + ADR-0006: the extractor never hard-deletes a fact.
-- When a new extraction contradicts an older fact (with strictly higher
-- confidence), the older row's `superseded_by` is set to the new row's
-- id. The current-truth view is `WHERE superseded_by IS NULL`; that's
-- what `recall_user_facts` returns by default. The audit/debug surface
-- (verify.py, future admin tools) can opt into the full history.
--
-- Indexed because every read filters on it. Partial index on the common
-- "current rows only" case keeps the index tiny — superseded rows are the
-- minority.
-- =============================================================================

ALTER TABLE semantic_facts
    ADD COLUMN IF NOT EXISTS superseded_by UUID
        REFERENCES semantic_facts(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS semantic_facts_current_idx
    ON semantic_facts (owner_user_id, scope, agent_id, memory_type)
    WHERE superseded_by IS NULL;
