# Manix — convenience targets. The canonical commands still work directly
# (docker compose up, uv run pytest, …); these just shorten the common ones
# and front the first-run setup/doctor flow.

.DEFAULT_GOAL := help
COMPOSE := docker compose

.PHONY: help setup doctor up down logs reset test

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

setup: ## Interactive first-run bootstrap (.env + keys + launch)
	@bash ops/setup.sh

doctor: ## Preflight health check (Docker, .env, keys, ports, Ollama)
	@bash ops/doctor.sh

up: ## Build + start the full stack
	$(COMPOSE) up --build

down: ## Stop the stack (keeps volumes)
	$(COMPOSE) down

logs: ## Tail backend logs
	$(COMPOSE) logs -f backend

reset: ## Nuke volumes and rebuild from scratch (DESTROYS DB)
	$(COMPOSE) down -v && $(COMPOSE) up --build

test: ## Run backend + frontend test suites
	cd backend && uv run pytest
	cd frontend && pnpm test
