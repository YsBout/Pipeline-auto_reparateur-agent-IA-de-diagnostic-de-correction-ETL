# Commandes du quotidien. `make help` liste les cibles.
# Lancer tous les services : `make -j4 dev` (ou une cible `dev-*` par terminal).

.DEFAULT_GOAL := help
API_PORT ?= 8000
WORKER_PORT ?= 8001

.PHONY: help setup dev dev-api dev-worker dev-inngest dev-web db-start db-stop db-reset \
	gen-api lint format typecheck test check

help: ## Affiche cette aide
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

setup: ## Installe les dépendances Python et JS, crée .env
	uv sync
	pnpm install
	@test -f .env || cp .env.example .env
	@grep -q '^SECRETS_MASTER_KEY=.' .env || { \
		grep -v '^SECRETS_MASTER_KEY=' .env > .env.tmp; \
		echo "SECRETS_MASTER_KEY=$$(openssl rand -base64 32)" >> .env.tmp; \
		mv .env.tmp .env; }
	@grep -q '^APP_SIGNING_SECRET=.' .env || { \
		grep -v '^APP_SIGNING_SECRET=' .env > .env.tmp; \
		echo "APP_SIGNING_SECRET=$$(openssl rand -base64 32)" >> .env.tmp; \
		mv .env.tmp .env; }

dev: dev-api dev-worker dev-inngest dev-web ## Lance API, worker, Inngest et web (avec -j4)

dev-api: ## API FastAPI sur :8000
	uv run uvicorn autorepair_api.main:app --reload --port $(API_PORT)

dev-worker: ## Worker Inngest sur :8001
	uv run uvicorn autorepair_worker.main:app --reload --port $(WORKER_PORT)

dev-inngest: ## Serveur Inngest local sur :8288
	pnpm inngest:dev

dev-web: ## Interface Next.js sur :3000
	pnpm --filter @autorepair/web dev

db-start: ## Démarre Supabase en local (Docker requis)
	pnpm supabase start

db-stop: ## Arrête Supabase local
	pnpm supabase stop

db-reset: ## Recrée la base locale : migrations + seed
	pnpm supabase db reset

gen-api: ## Régénère openapi.json et le client TypeScript
	uv run python -m autorepair_api.openapi > apps/api/openapi.json
	pnpm --filter @autorepair/web gen:api

lint: ## Ruff et ESLint
	uv run ruff check .
	uv run ruff format --check .
	pnpm --filter @autorepair/web lint

format: ## Formate le code Python
	uv run ruff check --fix .
	uv run ruff format .

typecheck: ## mypy et tsc
	uv run mypy packages/core/src apps/api/src apps/worker/src
	pnpm --filter @autorepair/web typecheck

test: ## pytest et Vitest
	uv run pytest
	pnpm --filter @autorepair/web test

check: lint typecheck test ## Tous les contrôles, comme la CI
