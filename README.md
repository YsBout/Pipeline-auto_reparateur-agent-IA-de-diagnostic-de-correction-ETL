# Pipeline auto-réparateur

Plateforme SaaS qui détecte la panne d'un pipeline ETL, la diagnostique, propose un correctif testé en sandbox et le soumet à validation humaine sous forme de Pull Request.

- Spécification : [Cahier des charges](./Cahier%20des%20charges%20—%20Pipeline%20auto-réparateur%20(SaaS).md)
- Synthèse : [CONTEXTE.md](./CONTEXTE.md) · Suivi : [AVANCEMENT.md](./AVANCEMENT.md)

## Structure du monodépôt

| Dossier | Rôle | Pile |
| --- | --- | --- |
| `apps/api` | API REST publique, source de l'OpenAPI | FastAPI, Pydantic |
| `apps/worker` | Fonctions Inngest : étapes durables de l'agent | Inngest, FastAPI |
| `apps/web` | Interface web | Next.js 16, React 19, Tailwind 4 |
| `packages/core` | Code Python partagé : configuration, accès à la base par tenant, comptes et rôles, audit, secrets | psycopg, pydantic, cryptography |
| `supabase` | Base locale : configuration, migrations, données de test | Supabase CLI |

Python est géré par **uv** (workspace, Python 3.12), JavaScript par **pnpm** (workspace). Un seul fichier de verrouillage par écosystème, à la racine.

## Prérequis

- [uv](https://docs.astral.sh/uv/) ≥ 0.9 (installe Python 3.12 tout seul)
- Node.js ≥ 22 et pnpm 10 (`corepack enable`)
- Docker, uniquement pour Supabase local
- `make`

## Installation

```bash
make setup        # uv sync + pnpm install + copie de .env.example vers .env
make db-start     # Supabase local (Docker) ; `pnpm supabase status` affiche les clés à reporter dans .env
```

## Lancer les services

```bash
make -j4 dev      # tout d'un coup, ou une cible par terminal :
make dev-api      # API         http://127.0.0.1:8000  (documentation : /docs)
make dev-worker   # worker      http://127.0.0.1:8001
make dev-inngest  # Inngest     http://127.0.0.1:8288  (tableau de bord local)
make dev-web      # interface   http://localhost:3000
```

| Service local | Port |
| --- | --- |
| API Supabase | 54321 |
| PostgreSQL | 54322 |
| Supabase Studio | 54323 |
| Boîte mail de test (Inbucket) | 54324 |

Vérifier la chaîne Inngest → worker :

```bash
curl -X POST http://127.0.0.1:8288/e/dev -H 'content-type: application/json' \
  -d '{"name":"autorepair/ping","data":{}}'
```

Le run de la fonction `ping` apparaît dans le tableau de bord Inngest.

## Tests

Les tests de base de données créent une base jetable, y appliquent `supabase/migrations`, puis la suppriment. Ils utilisent Supabase local (`make db-start`) ou tout PostgreSQL 15+ avec pgvector, désigné par `TEST_ADMIN_DATABASE_URL` (superutilisateur). Sans serveur, ils sont ignorés en local ; en CI (`REQUIRE_DB=1`), ils échouent.

```bash
TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres uv run pytest
```

La suite `packages/core/tests/test_tenant_isolation.py` vérifie l'isolation entre tenants. Elle refuse aussi toute nouvelle table du schéma `app` qui n'aurait pas sa politique RLS.

## Contrôles

```bash
make check        # lint + types + tests (identique à la CI)
make format       # formatage Python
make gen-api      # après un changement d'API : régénère openapi.json et le client TypeScript
make db-reset     # rejoue les migrations et le seed
```

La CI (`.github/workflows`) exécute ruff, mypy, pytest, ESLint, tsc, Vitest et le build Next.js. Elle vérifie aussi que le schéma OpenAPI et le client TypeScript sont à jour, et lance Semgrep et gitleaks. Dependabot met à jour les dépendances uv, npm et GitHub Actions chaque semaine.

## API

L'API est versionnée sous `/v1`. Elle s'authentifie par un jeton Supabase Auth (`Authorization: Bearer …`) et sa documentation interactive est sur `/docs`. En local, `SUPABASE_JWT_SECRET` peut contenir le secret HS256 du projet ; sinon les jetons sont vérifiés par les clés publiques (JWKS) de `SUPABASE_URL`.

## Règles

- Données synthétiques uniquement en développement et en préproduction, jamais de données clients.
- Ne jamais versionner `.env` ni aucune clé.
- Une branche courte et une Pull Request pour chaque changement, même quand on travaille seul.
