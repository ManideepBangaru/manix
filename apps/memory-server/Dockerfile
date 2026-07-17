# syntax=docker/dockerfile:1.7
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# uv for fast, deterministic installs (matches the rest of the monorepo).
COPY --from=ghcr.io/astral-sh/uv:0.5.4 /uv /uvx /usr/local/bin/

# Copy everything first (the src-layout hatchling build needs `src/` present
# at install time). Once the package stabilises we can split this into a
# deps-only layer for better cache reuse.
COPY pyproject.toml ./
COPY src ./src
COPY migrations ./migrations
COPY scripts ./scripts

RUN uv venv /opt/venv && \
    . /opt/venv/bin/activate && \
    uv pip install --no-cache .

ENV PATH="/opt/venv/bin:${PATH}"

EXPOSE 8765

CMD ["python", "-m", "memory_server.server"]
