-- =============================================================================
-- 005_unique_current_fact.sql — one CURRENT row per distinct fact.
--
-- `apply_extraction` short-circuits an already-applied source and the model is
-- told not to restate existing facts, but neither is a guarantee: two threads
-- can assert the same thing, and the extractor only sees the top
-- DEFAULT_RECALL_LIMIT facts when deciding what is new. The result is
-- duplicate current rows, which then all get spliced into the profile block.
--
-- The index is PARTIAL, and that is the whole design. A full-history unique
-- constraint would be wrong: "I like sci-fi" → "I don't like sci-fi" → "I like
-- sci-fi again" is a legitimate sequence, and the third assertion's tuple
-- matches the first's. Unique across history would silently drop it and leave
-- the user's current preference inverted, with no error anywhere. What we
-- actually want is "one row per distinct fact among rows that are currently
-- true", which is exactly `WHERE superseded_by IS NULL`.
--
-- The dedup below DELETES NOTHING. The obvious way to make room for the index
-- is to delete duplicates, but that is unrecoverable user memory, and any
-- `superseded_by` pointing at a deleted row would be nulled by the FK's
-- ON DELETE SET NULL — quietly promoting a superseded row back to current
-- truth. Instead duplicates are superseded by their own survivor, using the
-- table's existing mechanism: nothing is lost, the audit trail
-- (`include_superseded=True`) still shows every row, and the rows leave the
-- partial index's predicate on their own.
--
-- Survivor = highest confidence, then newest, matching `recall_facts`' own
-- ordering, so the row that survives is the one a reader would have seen.
-- =============================================================================

WITH ranked AS (
    SELECT id,
           first_value(id) OVER (
               PARTITION BY owner_user_id, scope, agent_id, memory_type, md5(fact)
               ORDER BY confidence DESC NULLS LAST, created_at DESC, id DESC
           ) AS survivor
    FROM semantic_facts
    WHERE superseded_by IS NULL
)
UPDATE semantic_facts f
SET superseded_by = r.survivor,
    updated_at = now()
FROM ranked r
WHERE f.id = r.id AND r.id <> r.survivor;

CREATE UNIQUE INDEX IF NOT EXISTS semantic_facts_current_fact_uq
    ON semantic_facts (owner_user_id, scope, agent_id, memory_type, md5(fact))
    WHERE superseded_by IS NULL;
