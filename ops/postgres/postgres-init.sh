#!/usr/bin/env bash
# =============================================================================
# postgres-init.sh — runs once on first container boot via
# /docker-entrypoint-initdb.d/. Creates the `memory` database alongside the
# default `harness` database.
#
# Step 1 only: we leave pgvector OFF for now. The Step-2 follow-up swaps the
# postgres image to `pgvector/pgvector:pg16` and appends:
#     psql -U "$POSTGRES_USER" -d memory -c "CREATE EXTENSION IF NOT EXISTS vector;"
# (see memory plan D8 + docs/plans/memory-architecture-plan.md Step 2).
# =============================================================================
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB}" <<-EOSQL
    CREATE DATABASE memory;
EOSQL
