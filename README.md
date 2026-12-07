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
- ni `make` ni bash : sous Windows, `install.cmd`, `dev.cmd` et `scripts\autorepair.ps1` suffisent

`scripts/install.sh` installe lui-même uv, Node.js et pnpm s'ils manquent, dans `~/.local`, sans `sudo` (`--dry-run` pour voir ce qu'il ferait).

## Installation

Sous Windows : double-cliquer sur `install.cmd` (prérequis par winget, dépendances, `.env`, Supabase local), puis sur `dev.cmd`, qui lance API, worker, Inngest et interface (Ctrl+C arrête tout).

Sous Linux ou macOS :

```bash
scripts/install.sh            # prérequis, dépendances, .env, Supabase local, apps/web/.env.local
uv run python scripts/dev.py  # lance les quatre services
```

Pour voir l'agent réparer une panne réelle en local (base PostgreSQL locale, dépôt dbt, sandbox) : bouton **« Lancer une démo »** du tableau de bord, ou `scripts\autorepair.ps1 simulate -Email vous@exemple.fr` ; voir [docs/SIMULATION.md](./docs/SIMULATION.md).

Le guide complet est dans [docs/INSTALLATION.md](./docs/INSTALLATION.md) : étapes manuelles, premier parcours, intégrations (GitHub, LLM, e-mail, E2B, S3), préproduction et dépannage.

Évolution vers un système d'agents spécialisés : [docs/SYSTEME_MULTI_AGENT.md](./docs/SYSTEME_MULTI_AGENT.md).

## Lancer les services

`dev.cmd` (ou `scripts\autorepair.ps1 dev`) lance tout d'un coup :

| Service | Adresse |
| --- | --- |
| API | http://127.0.0.1:8000 (documentation : /docs) |
| Worker | http://127.0.0.1:8001 |
| Inngest | http://127.0.0.1:8288 (tableau de bord local) |
| Interface | http://localhost:3000 |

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

Les tests de base de données créent une base jetable, y appliquent `supabase/migrations`, puis la suppriment. Ils utilisent Supabase local (`scripts\autorepair.ps1 db-start`) ou tout PostgreSQL 15+ avec pgvector, désigné par `TEST_ADMIN_DATABASE_URL` (superutilisateur). Sans serveur, ils sont ignorés en local ; en CI (`REQUIRE_DB=1`), ils échouent.

```bash
TEST_ADMIN_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres uv run pytest
```

La suite `packages/core/tests/test_tenant_isolation.py` vérifie l'isolation entre tenants. Elle refuse aussi toute nouvelle table du schéma `app` qui n'aurait pas sa politique RLS.

## Contrôles

```powershell
scripts\autorepair.ps1 check     # lint + types + tests (identique à la CI)
scripts\autorepair.ps1 format    # formatage Python
scripts\autorepair.ps1 gen-api   # après un changement d'API : régénère openapi.json et le client TypeScript
scripts\autorepair.ps1 db-reset  # rejoue les migrations et le seed
scripts\autorepair.ps1 bench     # banc d'injection de pannes (120 pannes), comparé à bench/baseline.json
```

La CI (`.github/workflows`) exécute ruff, mypy, pytest, ESLint, tsc, Vitest et le build Next.js. Elle vérifie aussi que le schéma OpenAPI et le client TypeScript sont à jour, et lance Semgrep et gitleaks. Dependabot met à jour les dépendances uv, npm et GitHub Actions chaque semaine.

## API

L'API est versionnée sous `/v1`. Elle s'authentifie par un jeton Supabase Auth (`Authorization: Bearer …`) et sa documentation interactive est sur `/docs`. En local, `SUPABASE_JWT_SECRET` peut contenir le secret HS256 du projet ; sinon les jetons sont vérifiés par les clés publiques (JWKS) de `SUPABASE_URL`.

## Brancher un orchestrateur (webhook générique)

1. Créer un compte de service portant `events:ingest`, puis une clé (affichée une seule fois) :
   `POST /v1/tenants/{id}/service-accounts` puis `POST /v1/tenants/{id}/service-accounts/{sa}/keys`.
2. Pousser chaque run en échec :

```bash
curl -X POST http://127.0.0.1:8000/v1/events/runs \
  -H "Authorization: Bearer ark_…" -H 'content-type: application/json' \
  -d '{"pipeline": {"external_id": "orders_daily", "orchestrator": "airflow"},
       "run": {"external_id": "manual__2026-10-23", "task_id": "load_orders"},
       "logs": "…logs de la tâche…"}'
```

Avec Airflow, l'appel se place dans un `on_failure_callback` qui lit le log de la tâche. Le pipeline est enregistré au premier événement, avec le niveau d'autonomie 1. Un run déjà reçu est accepté sans effet, et les échecs répétés s'ajoutent à l'incident ouvert. Le worker qualifie ensuite l'incident : `GET /v1/tenants/{id}/incidents/{incident}` renvoie la catégorie, la cause en clair, la confiance et les preuves.

## L'agent en développement

Le worker déroule les étapes 2 à 4 pour chaque incident : qualification, recherche en mémoire, puis correctif du catalogue. Pour lui faire lire un dépôt sans connecteur Git, renseigner `DEV_WORKSPACES_DIR` (dossier parent des dépôts locaux), puis donner au pipeline `"repository": "<sous-dossier>"`. Le correctif proposé et son diff apparaissent dans `GET /v1/tenants/{id}/incidents/{incident}`. L'agent ne modifie jamais les fichiers : il ne fait que proposer.

## Brancher GitHub

1. Créer une App GitHub, avec les permissions **Contents** et **Pull requests** en écriture. Cocher *Request user authorization (OAuth) during installation* et faire pointer l'URL de retour vers l'interface, qui transmettra `installation_id`, `code` et `state` à `POST /v1/git/github/callback`.
2. Renseigner `GITHUB_APP_ID`, `GITHUB_APP_SLUG`, `GITHUB_APP_PRIVATE_KEY`, `GITHUB_CLIENT_ID` et `GITHUB_CLIENT_SECRET`.
3. Le client ouvre `GET /v1/tenants/{id}/git/github/install-url`, installe l'App sur le dépôt de son pipeline, puis renseigne `"repository": "owner/repo"` sur le pipeline.

L'agent lit alors la branche par défaut, prouve son correctif en sandbox et ouvre une Pull Request. Il ne modifie jamais la branche par défaut.

4. Abonner l'App aux événements **Pull request** et **Installation** : URL `POST /v1/webhooks/github`, secret `GITHUB_WEBHOOK_SECRET`.

Fusionner la Pull Request, ou l'approuver avec `POST /v1/tenants/{id}/fixes/{fix}/approve`, applique le correctif. L'incident passe alors « en vérification ». Le run réussi suivant le résout et enrichit la mémoire. Si le même échec revient, l'agent ouvre une Pull Request de retour arrière. Fermer la Pull Request, ou appeler `…/reject` avec un commentaire obligatoire, rejette le correctif.

## Règles

- Données synthétiques uniquement en développement et en préproduction, jamais de données clients.
- Ne jamais versionner `.env` ni aucune clé.
- Une branche courte et une Pull Request pour chaque changement, même quand on travaille seul.
