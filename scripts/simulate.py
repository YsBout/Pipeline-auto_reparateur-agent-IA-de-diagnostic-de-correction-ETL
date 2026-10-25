"""Simulation locale de bout en bout : une vraie panne dbt, réparée par l'agent.

    uv run python scripts/simulate.py --email vous@exemple.fr

Prépare, sur Supabase local uniquement :
1. une base « client » de démonstration (schéma `demo_shop`) et un rôle en lecture seule ;
2. un dépôt dbt local (`.simulation/workspaces/shop`) dont le modèle `fct_orders` lit une colonne
   renommée dans la source ;
3. dans votre tenant : le pipeline, le connecteur PostgreSQL vers la base de démonstration (la
   source du pipeline), un compte de service et sa clé d'ingestion ;
4. puis envoie l'échec du run à l'API, comme le ferait l'orchestrateur.

L'agent qualifie alors l'incident, lit l'échantillon dans la base locale, propose le correctif
et le teste en sandbox. Relançable : chaque exécution envoie un nouvel échec. Voir
docs/SIMULATION.md.
"""

import argparse
import asyncio
import secrets
import sys
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from autorepair_core import get_settings, pipelines
from autorepair_core.config import Settings
from autorepair_core.connectors import service as connectors
from autorepair_core.db import Database
from autorepair_core.secrets import SecretStore, key_provider_from_settings
from autorepair_core.tenancy import service_accounts
from autorepair_core.tenancy.models import Actor
from autorepair_core.tenancy.permissions import Permission

ROOT = Path(__file__).resolve().parent.parent
WORKSPACES = ROOT / ".simulation" / "workspaces"
ADMIN_URL = "postgresql://postgres:postgres@127.0.0.1:54322/postgres"

SCHEMA = "demo_shop"
READER = "autorepair_demo_reader"
REPOSITORY = "shop"
PIPELINE = "simulation-shop"
CONNECTOR = "Base locale de démonstration"
SERVICE_ACCOUNT = "simulation-locale"

# Le dépôt du client : le modèle lit `amount_eur`, que la source a renommée `amount`.
FILES = {
    "dbt_project.yml": "name: shop\nversion: '1.0.0'\nprofile: shop\nmodel-paths: ['models']\n",
    "models/marts/fct_orders.sql": (
        "{{ config(materialized='table') }}\n"
        "select\n    order_id,\n    amount_eur\nfrom {{ ref('stg_orders') }}\n"
    ),
    "README.md": "Dépôt de démonstration de la simulation locale (docs/SIMULATION.md).\n",
}
# Ce qu'écrirait `dbt run` en échouant.
LOGS = "\n".join(
    [
        "12:00:01  Running with dbt=1.9.0",
        "12:00:02  1 of 1 START sql table model marts.fct_orders .................. [RUN]",
        "12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)",
        '  column "amount_eur" does not exist',
        '  HINT:  Perhaps you meant to reference the column "stg_orders.amount".',
        "12:00:02  Done. PASS=0 WARN=0 ERROR=1 SKIP=0 TOTAL=1",
    ]
)
ROWS = [(1, 10.50, "2026-10-01"), (2, 7.00, "2026-10-01"), (3, 23.90, "2026-10-02")]


@dataclass
class Simulation:
    tenant_id: UUID
    user_id: UUID
    pipeline_id: UUID
    connector_id: UUID
    api_key: str


def find_member(admin_url: str, email: str, slug: str | None) -> tuple[UUID, UUID]:
    """Tenant (le premier, ou celui de `slug`) et identifiant de l'utilisateur."""
    query = (
        "select m.tenant_id, u.id from app.users u "
        "join app.memberships m on m.user_id = u.id "
        "join app.tenants t on t.id = m.tenant_id "
        "where u.email = lower(%s) and (%s::text is null or t.slug = %s) "
        "order by m.created_at limit 1"
    )
    with psycopg.connect(admin_url) as conn:
        row = conn.execute(query, (email, slug, slug)).fetchone()
    if row is None:
        sys.exit(
            f"Aucun tenant pour {email} : connectez-vous d'abord à l'interface "
            "(http://localhost:3000) et créez votre tenant."
        )
    return row[0], row[1]


def prepare_source(admin_url: str) -> str:
    """Base « client » et rôle en lecture seule ; renvoie le nouveau mot de passe du rôle."""
    password = secrets.token_urlsafe(18)
    with psycopg.connect(admin_url, autocommit=True) as conn:
        exists = conn.execute("select 1 from pg_roles where rolname = %s", (READER,)).fetchone()
        statement = "alter" if exists else "create"
        statement += " role {} login password {}"
        # Nom constant du script, échappé comme identifiant ; mot de passe en littéral échappé.
        conn.execute(  # nosemgrep: sqlalchemy-execute-raw-query, formatted-sql-query
            sql.SQL(statement).format(sql.Identifier(READER), sql.Literal(password))
        )
        conn.execute(  # nosemgrep: sqlalchemy-execute-raw-query, formatted-sql-query
            sql.SQL(
                "create schema if not exists {schema};"
                "create table if not exists {schema}.stg_orders"
                " (order_id integer primary key, amount numeric(10, 2), ordered_at date);"
                "grant usage on schema {schema} to {reader};"
                "grant select on all tables in schema {schema} to {reader};"
            ).format(schema=sql.Identifier(SCHEMA), reader=sql.Identifier(READER))
        )
        with conn.cursor() as cur:
            cur.executemany(  # nosemgrep: sqlalchemy-execute-raw-query, formatted-sql-query
                sql.SQL(
                    "insert into {}.stg_orders values (%s, %s, %s) on conflict do nothing"
                ).format(sql.Identifier(SCHEMA)),
                ROWS,
            )
    return password


def prepare_workspace(root: Path) -> Path:
    """Dépôt dbt local. L'agent ne le modifie jamais : il propose seulement."""
    base = root / REPOSITORY
    for name, content in FILES.items():
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8", newline="\n")
    return base


async def prepare_tenant(
    db: Database,
    store: SecretStore,
    tenant_id: UUID,
    user_id: UUID,
    admin_url: str,
    password: str,
) -> Simulation:
    actor = Actor(type="user", id=user_id)
    existing = await pipelines.list_pipelines(db, tenant_id, user_id)
    found = [p for p in existing if p.external_id == PIPELINE]
    if found:
        pipeline = await pipelines.update_pipeline(
            db, tenant_id, actor, found[0].id, repository=REPOSITORY,
            autonomy_level=pipelines.AutonomyLevel.SUGGESTION,
        )  # fmt: skip
    else:
        pipeline = await pipelines.create_pipeline(
            db, tenant_id, actor, name="Commandes (simulation)", orchestrator="dbt",
            external_id=PIPELINE, repository=REPOSITORY,
        )  # fmt: skip

    # Connecteur recréé à chaque fois : il porte le mot de passe du rôle, renouvelé ci-dessus.
    for old in await connectors.list_connectors(db, tenant_id, user_id):
        if old.name == CONNECTOR:
            await connectors.delete_connector(db, store, tenant_id, actor, old.id)
    target = conninfo_to_dict(admin_url)
    connector = await connectors.create_connector(
        db, store, tenant_id, actor, kind="postgres", name=CONNECTOR,
        config={
            "host": target.get("host") or "127.0.0.1", "port": int(target.get("port") or 5432),
            "database": target.get("dbname") or "postgres", "user": READER,
            "sslmode": "disable", "default_schema": SCHEMA,
        },
        secret=password,
    )  # fmt: skip
    await connectors.attach_source(db, tenant_id, actor, pipeline.id, connector.id)

    accounts = await service_accounts.list_service_accounts(db, tenant_id, user_id)
    account = next((a for a in accounts if a.name == SERVICE_ACCOUNT and not a.disabled_at), None)
    if account is None:
        account = await service_accounts.create_service_account(
            db, tenant_id, user_id, SERVICE_ACCOUNT, frozenset({Permission.EVENTS_INGEST})
        )
    _, key = await service_accounts.create_api_key(
        db, tenant_id, user_id, account.id, timedelta(days=1)
    )
    return Simulation(tenant_id, user_id, pipeline.id, connector.id, key)


def failure_event() -> dict[str, object]:
    return {
        "pipeline": {
            "external_id": PIPELINE,
            "orchestrator": "dbt",
            "name": "Commandes (simulation)",
        },
        "run": {"external_id": f"simulation-{secrets.token_hex(4)}", "status": "failed"},
        "logs": LOGS,
    }


def send_failure(api_url: str, key: str) -> dict[str, object]:
    response = httpx.post(
        f"{api_url}/v1/events/runs",
        json=failure_event(),
        headers={"Authorization": f"Bearer {key}"},
        timeout=15,
    )
    response.raise_for_status()
    result: dict[str, object] = response.json()
    return result


def set_workspaces_dir(path: Path) -> bool:
    """Renseigne DEV_WORKSPACES_DIR dans .env s'il est vide ; vrai si le fichier a changé."""
    sys.path.insert(0, str(ROOT / "scripts"))
    # Script voisin, chargé à la demande : même règle d'écriture de .env que l'installation.
    from configure import ENV, set_env

    return set_env(ENV, "DEV_WORKSPACES_DIR", path.as_posix())


def prepare_local(admin_url: str, settings: Settings) -> str | None:
    """Base « client » et dépôt local ; None si les services doivent d'abord être relancés."""
    print("==> Base « client » de démonstration")
    password = prepare_source(admin_url)
    print(f"  ✓ schéma {SCHEMA}, table stg_orders ({len(ROWS)} lignes)")
    print(f"  ✓ rôle {READER}, en lecture seule")

    print("==> Dépôt dbt local")
    workspace = prepare_workspace(WORKSPACES)
    print(f"  ✓ {workspace.relative_to(ROOT).as_posix()}")
    print("    fct_orders lit amount_eur, que la source a renommée amount")
    if set_workspaces_dir(WORKSPACES):
        print("  ! DEV_WORKSPACES_DIR ajouté à .env : redémarrez les services (make dev),")
        print("    puis relancez cette commande.")
        return None
    configured = Path(settings.dev_workspaces_dir or "").resolve()
    if configured != WORKSPACES.resolve():
        print(f"  ! DEV_WORKSPACES_DIR vaut {configured} :")
        print("    l'agent ne verra pas ce dépôt de démonstration.")
    if settings.github_app_id:
        # Avec une App GitHub, le worker lit les dépôts sur GitHub, pas les dossiers locaux.
        print("  ! GITHUB_APP_ID est renseigné : videz-le dans .env pour la simulation locale")
    return password


async def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--email", required=True, help="votre adresse de connexion à l'interface")
    parser.add_argument("--tenant", help="identifiant (slug) du tenant, si vous en avez plusieurs")
    parser.add_argument("--admin-url", default=ADMIN_URL, help="PostgreSQL superutilisateur local")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()

    settings = get_settings()
    if settings.is_production or settings.app_env != "development":
        sys.exit("Simulation réservée au développement local (APP_ENV=development).")
    password = prepare_local(args.admin_url, settings)
    if password is None:
        return

    print("==> Votre tenant : pipeline, source, clé d'ingestion")
    tenant_id, user_id = find_member(args.admin_url, args.email, args.tenant)
    db = Database(settings.database_url, min_size=1, max_size=2)
    await db.open()
    try:
        store = SecretStore(db, key_provider_from_settings(settings))
        simulation = await prepare_tenant(db, store, tenant_id, user_id, args.admin_url, password)
    finally:
        await db.close()
    print(f"  ✓ pipeline « Commandes (simulation) » → dépôt {REPOSITORY}, source {CONNECTOR}")
    print(f"  ✓ compte de service {SERVICE_ACCOUNT}, clé valable 24 h")

    print("==> Échec du run envoyé à l'API, comme le ferait l'orchestrateur")
    try:
        result = send_failure(args.api_url, simulation.api_key)
    except httpx.HTTPError as exc:
        sys.exit(f"API injoignable ({exc}) : lancez les services avec `make dev`, puis relancez.")
    incident = result.get("incident_id")
    print(f"  ✓ incident {incident}")
    print()
    print("Suivre la réparation :")
    print(f"  Incident        http://localhost:3000/incidents/{incident}")
    print("  Tableau de bord http://localhost:3000")
    print("  Étapes agent    http://127.0.0.1:8288  (Inngest : qualifier, corriger, tester)")


if __name__ == "__main__":
    asyncio.run(main())
