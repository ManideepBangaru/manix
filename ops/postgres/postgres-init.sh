#!/usr/bin/env bash
# =============================================================================
# postgres-init.sh — runs once on first container boot via
# /docker-entrypoint-initdb.d/. Creates the `memory` database alongside the
# default `harness` database AND enables the `vector` extension in `memory`.
#
# Step 2: the postgres image is `pgvector/pgvector:pg16`, which ships the
# extension binaries. Migration 002_document_interactions.sql also issues
# CREATE EXTENSION IF NOT EXISTS vector as a safety net for pgdata volumes
# initialised before this hook landed.
# =============================================================================
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB}" <<-EOSQL
    CREATE DATABASE memory;
EOSQL

psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname memory <<-EOSQL
    CREATE EXTENSION IF NOT EXISTS vector;
EOSQL
