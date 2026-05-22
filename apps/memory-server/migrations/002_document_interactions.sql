-- =============================================================================
-- 002_document_interactions.sql — Tier 3 (episodic event log: documents only).
--
-- Plan §4.2 + §3.1: document interactions are the v1 episodic surface. A
-- generic `record_event` / `search_episodic` table is deferred until a real
-- second event type emerges (see plan §3.1 "Deferred to first non-document
-- episodic event type").
--
-- pgvector:
--   Enabled defensively here so the migration also works against a pgdata
--   volume that pre-dates the postgres-init.sh extension hook. The newer
--   ops/postgres/postgres-init.sh CREATEs it on fresh volumes; this CREATE
--   EXTENSION is the safety net for existing ones.
--
-- Embedding dimension is locked at 1536 (text-embedding-3-small, plan D3).
-- Changing the model in v2 means a new column or a new table; the dim is
-- not config-driven on purpose.
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS vector;

DO $$ BEGIN
    CREATE TYPE doc_feedback AS ENUM ('like', 'dislike', 'neutral');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

CREATE TABLE IF NOT EXISTS document_interactions (
    id            UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    owner_user_id TEXT         NOT NULL,
    agent_id      TEXT         NOT NULL,
    -- Optional harness thread the interaction originated from. The harness
    -- fills this in via the control-plane route (ADR-0002); Claude Desktop
    -- and other clients may leave it NULL.
    thread_id     TEXT,
    -- Pointer to the underlying document (filename, URL, content hash). The
    -- server doesn't dereference it; clients use it to correlate uploads.
    doc_ref       TEXT,
    doc_summary   TEXT         NOT NULL,
    -- NULL ≠ 'neutral'. NULL means "user has not reacted yet"; 'neutral'
    -- means "user explicitly said meh". Plan §4.2 makes this distinction
    -- load-bearing for the recall surface.
    feedback      doc_feedback,
    -- Filled by the agent at write time. Plan §10 "things to push back on":
    -- cheap to fill now, expensive to backfill.
    context_tags  TEXT[]       NOT NULL DEFAULT '{}',
    -- Embedding of `doc_summary`, not the raw document (plan §4.2).
    embedding     VECTOR(1536) NOT NULL,
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS doc_int_user_agent_recent
    ON document_interactions (owner_user_id, agent_id, created_at DESC);

-- ivfflat for approximate cosine search. lists=100 is the pgvector default
-- recommendation for tables in the low-thousands; revisit when the table
-- crosses ~10k rows. Single-user v1 won't get there for a long while.
CREATE INDEX IF NOT EXISTS doc_int_embedding
    ON document_interactions
    USING ivfflat (embedding vector_cosine_ops)
    WITH (lists = 100);

CREATE INDEX IF NOT EXISTS doc_int_owner_recent
    ON document_interactions (owner_user_id, created_at DESC);
