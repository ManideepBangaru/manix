#!/usr/bin/env bash
# =============================================================================
# ops/doctor.sh — preflight health check for a Manix install.
#
# Verifies the things that, when missing, cause a confusing late failure:
#   - Docker installed + daemon running
#   - docker compose subcommand available
#   - .env present
#   - LANGSMITH_API_KEY set (the production runtime refuses to boot without it)
#   - at least one cloud provider key set (so autoseed can create a usable agent)
#   - the host ports we publish (3000/2024/5432/8765) are free or already ours
#   - Ollama reachable (informational — only matters for Ollama agents)
#
# Exit code: 0 if no hard failures, 1 otherwise. Run directly or via
# `make doctor`. Safe to run repeatedly.
# =============================================================================
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT/.env"

PASS=0; WARN=0; FAIL=0
green()  { printf '  \033[32m✓\033[0m %s\n' "$1"; PASS=$((PASS+1)); }
warn()   { printf '  \033[33m!\033[0m %s\n' "$1"; WARN=$((WARN+1)); }
fail()   { printf '  \033[31m✗\033[0m %s\n' "$1"; FAIL=$((FAIL+1)); }
note()   { printf '    \033[2m%s\033[0m\n' "$1"; }

# Read KEY's value from .env (ignores comments/whitespace). Empty if unset.
env_val() {
  [ -f "$ENV_FILE" ] || { printf ''; return; }
  grep -E "^${1}=" "$ENV_FILE" 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '[:space:]'
}

# True if something is listening on localhost:$1 (bash /dev/tcp builtin).
port_in_use() {
  (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null && { exec 3>&- 3<&-; return 0; } || return 1
}

echo "Manix doctor — preflight checks"
echo

echo "Docker"
if command -v docker >/dev/null 2>&1; then
  if docker info >/dev/null 2>&1; then
    green "Docker installed and daemon running"
  else
    fail "Docker installed but the daemon isn't running — start Docker Desktop / dockerd"
  fi
else
  fail "Docker not found — install Docker (https://docs.docker.com/get-docker/)"
fi
if docker compose version >/dev/null 2>&1; then
  green "docker compose available"
else
  fail "'docker compose' subcommand missing — need Compose v2"
fi
echo

echo "Configuration (.env)"
if [ -f "$ENV_FILE" ]; then
  green ".env present"

  if [ -n "$(env_val LANGSMITH_API_KEY)" ]; then
    green "LANGSMITH_API_KEY set"
  else
    fail "LANGSMITH_API_KEY is empty — the LangGraph production runtime won't boot without it"
    note "Free tier is fine: https://smith.langchain.com"
  fi

  if [ -n "$(env_val ANTHROPIC_API_KEY)" ] || [ -n "$(env_val OPENAI_API_KEY)" ] || [ -n "$(env_val GOOGLE_API_KEY)" ]; then
    green "At least one cloud provider key set (autoseed can create a default agent)"
  else
    warn "No ANTHROPIC/OPENAI/GOOGLE key set — no agent will be autoseeded"
    note "Set one in .env, or plan to create an Ollama agent yourself in the UI"
  fi

  tok="$(env_val MEMORY_SERVER_BEARER_TOKEN)"
  if [ -z "$tok" ] || [ "$tok" = "dev-token-change-me" ]; then
    warn "MEMORY_SERVER_BEARER_TOKEN is unset or the default — fine for local, rotate before exposing"
  else
    green "MEMORY_SERVER_BEARER_TOKEN customised"
  fi
else
  fail ".env not found — run ./ops/setup.sh (or 'make setup') to create it"
fi
echo

echo "Host ports"
for entry in "3000:frontend" "2024:backend" "5432:postgres" "8765:memory-server"; do
  p="${entry%%:*}"; svc="${entry##*:}"
  if port_in_use "$p"; then
    if docker compose -f "$ROOT/docker-compose.yml" ps --status running 2>/dev/null | grep -q "$svc"; then
      green "Port $p in use by the running manix $svc container"
    else
      warn "Port $p ($svc) is in use by something else — compose will fail to bind it"
    fi
  else
    green "Port $p ($svc) free"
  fi
done
echo

echo "Ollama (optional)"
ollama_url="$(env_val OLLAMA_BASE_URL)"; ollama_url="${ollama_url:-http://localhost:11434}"
probe="${ollama_url/host.docker.internal/localhost}"
if command -v curl >/dev/null 2>&1 && curl -fsS --max-time 2 "$probe/api/tags" >/dev/null 2>&1; then
  green "Ollama reachable at $probe"
else
  note "Ollama not reachable at $probe — only needed if you run Ollama-backed agents"
fi
echo

printf 'Summary: \033[32m%d ok\033[0m, \033[33m%d warnings\033[0m, \033[31m%d failures\033[0m\n' "$PASS" "$WARN" "$FAIL"
if [ "$FAIL" -gt 0 ]; then
  echo "Fix the failures above before 'docker compose up'."
  exit 1
fi
echo "Ready — run 'make up' (or 'docker compose up --build')."
exit 0
