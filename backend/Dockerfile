# =============================================================================
# Backend Dockerfile — LangGraph Server with custom HTTP routes mounted.
#
# Build:    docker build -t harness-backend .
# Run:      via docker-compose.yml
# =============================================================================

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_LINK_MODE=copy \
    UV_SYSTEM_PYTHON=1

# uv (fast Python package manager — required per CLAUDE.md)
COPY --from=ghcr.io/astral-sh/uv:0.5.4 /uv /usr/local/bin/uv

WORKDIR /app

# OS deps for asyncpg / psycopg / build steps
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        libpq-dev \
        curl \
    && rm -rf /var/lib/apt/lists/*

# ---- Python deps ----------------------------------------------------------
COPY pyproject.toml ./
RUN uv pip install --system -r pyproject.toml

# Install langgraph-cli (provides `langgraph` runtime)
RUN uv pip install --system "langgraph-cli[inmem]>=0.1.55"

# ---- Application code -----------------------------------------------------
COPY . .
RUN uv pip install --system -e .

EXPOSE 2024

# LangGraph Server reads ./langgraph.json, mounts the Starlette app via
# the http.app field, and exposes /threads, /runs, /assistants, /agents,
# /skills, /settings, ... on a single port.
CMD ["langgraph", "dev", "--host", "0.0.0.0", "--port", "2024", "--no-browser"]
