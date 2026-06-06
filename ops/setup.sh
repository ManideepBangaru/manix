#!/usr/bin/env bash
# =============================================================================
# ops/setup.sh — interactive first-run bootstrap for Manix.
#
# Walks a new user from a clean clone to a running stack:
#   1. checks Docker is installed + running
#   2. creates .env from .env.example if missing
#   3. prompts for the keys that matter (LangSmith required; a provider key
#      recommended; OpenAI optional for memory embeddings)
#   4. generates a random MEMORY_SERVER_BEARER_TOKEN if still the default
#   5. offers to bring the stack up
#
# Idempotent: existing non-empty values are shown as defaults and kept on a
# blank answer, so re-running never clobbers what you already set. Run
# directly or via `make setup`.
# =============================================================================
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT/.env"
EXAMPLE="$ROOT/.env.example"

bold()  { printf '\033[1m%s\033[0m\n' "$1"; }
dim()   { printf '\033[2m%s\033[0m\n' "$1"; }
ok()    { printf '  \033[32m✓\033[0m %s\n' "$1"; }
errx()  { printf '  \033[31m✗\033[0m %s\n' "$1" >&2; exit 1; }

env_val() {
  [ -f "$ENV_FILE" ] || { printf ''; return; }
  grep -E "^${1}=" "$ENV_FILE" 2>/dev/null | tail -1 | cut -d= -f2-
}

# set_env KEY VALUE — update KEY in-place if present, else append. Portable
# across macOS/BSD and GNU sed (we avoid sed -i entirely and rewrite the file).
set_env() {
  local key="$1" val="$2" tmp
  tmp="$(mktemp)"
  local found=0
  if [ -f "$ENV_FILE" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      case "$line" in
        "${key}="*) printf '%s=%s\n' "$key" "$val" >>"$tmp"; found=1 ;;
        *)          printf '%s\n' "$line" >>"$tmp" ;;
      esac
    done <"$ENV_FILE"
  fi
  [ "$found" -eq 1 ] || printf '%s=%s\n' "$key" "$val" >>"$tmp"
  mv "$tmp" "$ENV_FILE"
}

# prompt KEY "label" "required|optional" — ask, keeping the current value as
# the default. Required + empty + no current value loops until given.
prompt() {
  local key="$1" label="$2" req="$3" current answer
  current="$(env_val "$key")"
  while :; do
    if [ -n "$current" ]; then
      printf '  %s [keep current]: ' "$label"
    elif [ "$req" = "required" ]; then
      printf '  %s (required): ' "$label"
    else
      printf '  %s (optional, Enter to skip): ' "$label"
    fi
    IFS= read -r answer </dev/tty || answer=""
    if [ -z "$answer" ]; then
      if [ -n "$current" ]; then set_env "$key" "$current"; return; fi
      if [ "$req" = "required" ]; then printf '    this one is required — paste a value\n'; continue; fi
      set_env "$key" ""; return
    fi
    set_env "$key" "$answer"; return
  done
}

rand_token() {
  if command -v openssl >/dev/null 2>&1; then openssl rand -hex 24
  else head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n'; fi
}

bold "Manix setup"
echo

# --- 1. Docker -------------------------------------------------------------
if ! command -v docker >/dev/null 2>&1; then
  errx "Docker not found. Install it first: https://docs.docker.com/get-docker/"
fi
if ! docker info >/dev/null 2>&1; then
  errx "Docker daemon isn't running. Start Docker Desktop / dockerd, then re-run."
fi
ok "Docker is running"

# --- 2. .env ---------------------------------------------------------------
if [ ! -f "$ENV_FILE" ]; then
  [ -f "$EXAMPLE" ] || errx ".env.example not found at $EXAMPLE"
  cp "$EXAMPLE" "$ENV_FILE"
  ok "Created .env from .env.example"
else
  ok ".env already exists — will update in place, keeping current values"
fi
echo

# --- 3. Keys ---------------------------------------------------------------
bold "API keys"
dim  "LangSmith is required (the production runtime won't boot without it)."
dim  "Set at least one provider key so a default agent can be seeded."
prompt LANGSMITH_API_KEY  "LangSmith API key (free: smith.langchain.com)" required
prompt ANTHROPIC_API_KEY  "Anthropic API key (default supervisor model)"  optional
prompt OPENAI_API_KEY     "OpenAI API key (also powers memory embeddings)" optional
prompt GOOGLE_API_KEY     "Google AI API key"                              optional
echo

# --- 4. Memory bearer token ------------------------------------------------
tok="$(env_val MEMORY_SERVER_BEARER_TOKEN | tr -d '[:space:]')"
if [ -z "$tok" ] || [ "$tok" = "dev-token-change-me" ]; then
  set_env MEMORY_SERVER_BEARER_TOKEN "$(rand_token)"
  ok "Generated a random MEMORY_SERVER_BEARER_TOKEN"
else
  ok "Kept your existing MEMORY_SERVER_BEARER_TOKEN"
fi
echo

# --- 5. Sanity + launch ----------------------------------------------------
if [ -z "$(env_val ANTHROPIC_API_KEY | tr -d '[:space:]')$(env_val OPENAI_API_KEY | tr -d '[:space:]')$(env_val GOOGLE_API_KEY | tr -d '[:space:]')" ]; then
  printf '  \033[33m!\033[0m No provider key set — no agent will be autoseeded.\n'
  dim  "    You can still start the stack and create an Ollama agent in the UI."
fi
echo
bold "Done. .env is configured."
printf 'Start the stack now with a full build? [Y/n] '
IFS= read -r go </dev/tty || go="n"
case "$go" in
  ""|y|Y|yes|YES) exec docker compose -f "$ROOT/docker-compose.yml" up --build ;;
  *) dim "When ready: 'make up'  (or 'docker compose up --build')" ;;
esac
