-- =============================================================================
-- 004_extraction_cursors.sql — give the extractor a real high-water mark.
--
-- Until now the cursor existed ONLY as a side effect of inserting a fact: the
-- thread cursor was recovered by `find_last_source_cursor`, which read back the
-- most recent `semantic_facts.source` matching `thread:<tid>:up_to_msg:%`. Two
-- consequences, both live:
--
--   1. The extractor's own prompt says producing zero facts is the common
--      outcome. Zero facts means zero rows, which means no cursor, which means
--      the SAME slice is re-sent on the next turn — and the turn after that,
--      forever, growing each time. An LLM call per turn to re-examine text
--      already examined.
--   2. `find_last_source_cursor` matched with `LIKE` and an unescaped prefix,
--      so a `_` anywhere in a thread id is a single-character wildcard. Thread
--      ids are UUIDs today, which is the only reason this never bit.
--
-- The table below is written UNCONDITIONALLY on every apply, including a
-- zero-fact one, which is the whole point. `find_last_source_cursor` is deleted
-- in the same change, taking the LIKE bug with it.
--
-- Threads only, deliberately. The document path (`doc:<interaction_id>`) needs
-- "have we ever extracted from this interaction", not a moving cursor: a
-- document summary is immutable and extracted once, ever. That check stays an
-- existence test on `semantic_facts.source` — see `semantic.source_exists`,
-- which replaces the doc path's use of the deleted helper. The index below is
-- what keeps it cheap. Giving docs a row in a table whose columns are
-- `thread_id` and `last_msg_id` would be a lie for the sake of symmetry.
--
-- Not here: the `UNIQUE (owner, scope, agent_id, memory_type, md5(fact))`
-- constraint from the phase plan. It needs a dedup DELETE over existing rows
-- to be creatable, and there is no Postgres in this environment to run that
-- DELETE against. Deferred with its reasoning — see DEFERRED.md.
-- =============================================================================

CREATE TABLE IF NOT EXISTS extraction_cursors (
    owner_user_id  TEXT        NOT NULL,
    thread_id      TEXT        NOT NULL,
    -- Id of the last transcript message this owner/thread has been extracted
    -- through. The next slice is everything strictly after it.
    last_msg_id    TEXT        NOT NULL,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (owner_user_id, thread_id)
);

-- The doc path's idempotency check: `WHERE owner_user_id = %s AND source = %s`.
-- Equality, not LIKE — nothing to escape.
CREATE INDEX IF NOT EXISTS semantic_facts_source_idx
    ON semantic_facts (owner_user_id, source);
