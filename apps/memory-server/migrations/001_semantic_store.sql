-- =============================================================================
-- 001_semantic_store.sql — Tier 2 (long-term semantic store).
--
-- Shape is the locked namespace tuple from
-- docs/plans/memory-architecture-plan.md §2.1:
--   (owner_user_id, scope, agent_id, memory_type)
--
-- Why no embedding column yet:
--   Step 1's only read path is `recall_user_facts(scope?, agent_id?)` which
--   filters by the namespace tuple, not similarity. The `vector` extension is
--   already enabled in this DB (see ops/postgres/postgres-init.sh) so adding
--   an embedding column later is a single ALTER TABLE when Step 2 lands.
--
-- Why no `superseded_by` yet:
--   Extractor + conflict policy is Step 6 (ADR-0004). Adding it now would be
--   speculative scaffolding without a producer that uses it.
-- =============================================================================

CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

DO $$ BEGIN
    CREATE TYPE memory_scope AS ENUM ('global', 'agent');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE memory_type AS ENUM ('semantic', 'procedural');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

CREATE TABLE IF NOT EXISTS semantic_facts (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    owner_user_id   TEXT         NOT NULL,
    scope           memory_scope NOT NULL,
    -- `agent_id` is '*' when scope='global'. We keep it NOT NULL so the
    -- namespace tuple is always concrete in queries (no NULL-vs-eq footguns).
    agent_id        TEXT         NOT NULL DEFAULT '*',
    memory_type     memory_type  NOT NULL DEFAULT 'semantic',
    fact            TEXT         NOT NULL,
    confidence      REAL,
    source          TEXT,
    created_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ  NOT NULL DEFAULT now(),
    CONSTRAINT semantic_facts_global_agent_chk
        CHECK ((scope = 'global' AND agent_id = '*')
            OR (scope = 'agent'  AND agent_id <> '*'))
);

CREATE INDEX IF NOT EXISTS semantic_facts_namespace_idx
    ON semantic_facts (owner_user_id, scope, agent_id, memory_type);

CREATE INDEX IF NOT EXISTS semantic_facts_recent_idx
    ON semantic_facts (owner_user_id, created_at DESC);
