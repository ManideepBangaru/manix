# =============================================================================
# Backend Dockerfile — LangGraph production runtime image.
#
# Why not `langgraph dev`?
#   - `langgraph dev` is in-mem only by design: state is pickled to a local
#     directory and the runtime ignores any checkpointer baked into the graph.
#     It cannot be pointed at Postgres.
#   - The production runtime (this image) backs threads, runs, assistants,
#     checkpoints, and the queue with Postgres + Redis. Required for
#     time-travel / branching to work the way the SDK expects.
#
# Base: langchain/langgraph-api (the same image langgraph build produces).
# This image already has the server entrypoint; it discovers graphs + custom
# HTTP app from langgraph.json at /deps/harness/langgraph.json.
# =============================================================================

FROM langchain/langgraph-api:3.12

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# uv (per CLAUDE.md — never bare pip)
COPY --from=ghcr.io/astral-sh/uv:0.5.4 /uv /usr/local/bin/uv

# OS deps for psycopg / asyncpg — the base image is debian-slim and does not
# ship libpq headers.
USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential libpq-dev curl \
    && rm -rf /var/lib/apt/lists/*

# ---- Application code -----------------------------------------------------
# The production server expects the project under /deps/<name> and reads
# langgraph.json from that directory. We follow the same convention that
# `langgraph build` uses.
WORKDIR /deps/harness
COPY pyproject.toml ./
COPY . .

# Install our package (constraints.txt is provided by the base image so our
# pins line up with the runtime's pins for langgraph / langchain-core).
RUN uv pip install --system -c /api/constraints.txt -e .

# The langgraph-api base image's entrypoint reads LANGSERVE_GRAPHS, which is
# set from langgraph.json by `langgraph build`. Replicate that here so our
# graph + custom HTTP app are picked up automatically.
ENV LANGSERVE_GRAPHS='{"supervisor": "/deps/harness/src/harness/supervisor.py:make_supervisor_graph", "agent": "/deps/harness/src/harness/direct.py:make_direct_graph"}' \
    LANGGRAPH_HTTP='{"app": "/deps/harness/src/harness/control_plane/app.py:app"}'

EXPOSE 8000
# CMD inherited from base image — runs the production server on :8000 with
# Postgres (DATABASE_URI) + Redis (REDIS_URI) injected by docker-compose.
