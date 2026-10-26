# Commandes du quotidien. `make help` liste les cibles.
# Lancer tous les services : `make dev` (ou une cible `dev-*` par terminal).
# Sous Windows, sans make : `scripts\autorepair.ps1 <commande>` (voir docs/INSTALLATION.md).

.DEFAULT_GOAL := help
API_PORT ?= 8000
WORKER_PORT ?= 8001

.PHONY: help setup dev dev-api dev-worker dev-inngest dev-web db-start db-stop db-migrate db-reset \
	gen-api lint format typecheck test check bench bench-baseline simulate github-app

help: ## Affiche cette aide
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

setup: ## Installe les dépendances Python et JS, crée .env (secrets locaux générés)
	uv sync
	pnpm install
	uv run python scripts/configure.py

dev: ## Lance API, worker, Inngest et web dans ce terminal (Ctrl+C arrête tout)
	uv run python scripts/dev.py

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

db-migrate: ## Applique les migrations en attente à Supabase local (sans rien effacer)
	pnpm supabase migration up

db-reset: ## Recrée la base locale : migrations + seed
	pnpm supabase db reset

gen-api: ## Régénère openapi.json et le client TypeScript
	uv run python -m autorepair_api.openapi apps/api/openapi.json
	pnpm --filter @autorepair/web gen:api

lint: ## Ruff et ESLint
	uv run ruff check .
	uv run ruff format --check .
	pnpm --filter @autorepair/web lint

format: ## Formate le code Python
	uv run ruff check --fix .
	uv run ruff format .

typecheck: ## mypy et tsc
	uv run mypy
	pnpm --filter @autorepair/web typecheck

test: ## pytest et Vitest
	uv run pytest
	pnpm --filter @autorepair/web test

check: lint typecheck test ## Tous les contrôles, comme la CI

simulate: ## Simulation locale d'une panne réparée par l'agent (EMAIL=vous@exemple.fr)
	uv run python scripts/simulate.py --email $(EMAIL)

github-app: ## Crée l'App GitHub en un clic et remplit .env (ORG=organisation, facultatif)
	uv run python scripts/github_app.py $(if $(ORG),--org $(ORG))

bench: ## Banc d'injection de pannes, comparé à la référence
	uv run autorepair-bench --baseline bench/baseline.json

bench-baseline: ## Met à jour la référence du banc (après une amélioration voulue)
	uv run autorepair-bench --output bench/latest.json
	python3 -c "import json; d=json.load(open('bench/latest.json')); d.pop('results'); open('bench/baseline.json','w').write(json.dumps(d, indent=2, ensure_ascii=False) + '\\n')"
	rm bench/latest.json
