"""Simulation locale de bout en bout, en ligne de commande : une vraie panne dbt réparée.

    uv run python scripts/simulate.py --email vous@exemple.fr

Même scénario que le bouton « Lancer une démo » du tableau de bord (autorepair_core.demo), mais
l'échec passe par le webhook public, comme chez un client : un compte de service et sa clé
d'ingestion sont créés, puis l'échec du run est envoyé à l'API. Voir docs/SIMULATION.md.
"""

import argparse
import asyncio
import sys
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import httpx
import psycopg

from autorepair_core import demo, get_settings
from autorepair_core.config import Settings
from autorepair_core.db import Database
from autorepair_core.secrets import SecretStore, key_provider_from_settings
from autorepair_core.tenancy import service_accounts
from autorepair_core.tenancy.permissions import Permission

ROOT = Path(__file__).resolve().parent.parent
SERVICE_ACCOUNT = "simulation-locale"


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


async def ingestion_key(db: Database, tenant_id: UUID, user_id: UUID) -> str:
    """Clé `events:ingest` d'un compte de service dédié, valable 24 heures."""
    accounts = await service_accounts.list_service_accounts(db, tenant_id, user_id)
    account = next((a for a in accounts if a.name == SERVICE_ACCOUNT and not a.disabled_at), None)
    if account is None:
        account = await service_accounts.create_service_account(
            db, tenant_id, user_id, SERVICE_ACCOUNT, frozenset({Permission.EVENTS_INGEST})
        )
    _, key = await service_accounts.create_api_key(
        db, tenant_id, user_id, account.id, timedelta(days=1)
    )
    return key


def send_failure(api_url: str, key: str) -> dict[str, object]:
    response = httpx.post(
        f"{api_url}/v1/events/runs",
        json=demo.failure_event(),
        headers={"Authorization": f"Bearer {key}"},
        timeout=15,
    )
    response.raise_for_status()
    result: dict[str, object] = response.json()
    return result


def check_settings(settings: Settings) -> tuple[str, Path]:
    """Base superutilisateur et dossier des dépôts, renseignés par l'installation."""
    sys.path.insert(0, str(ROOT / "scripts"))
    # Script voisin : mêmes réglages par défaut que l'installation et `make dev`.
    from configure import ensure_dev_defaults

    if ensure_dev_defaults() or not settings.dev_workspaces_dir:
        sys.exit(
            ".env complété pour la démonstration : redémarrez les services (make dev ou "
            "dev.cmd), puis relancez cette commande."
        )
    if settings.github_app_id:
        # Avec une App GitHub, le worker lit les dépôts sur GitHub, pas les dossiers locaux.
        print("  ! GITHUB_APP_ID est renseigné : videz-le dans .env pour la simulation locale")
    return settings.demo_admin_database_url or "", Path(settings.dev_workspaces_dir)


async def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--email", required=True, help="votre adresse de connexion à l'interface")
    parser.add_argument("--tenant", help="identifiant (slug) du tenant, si vous en avez plusieurs")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()

    settings = get_settings()
    if settings.app_env != "development":
        sys.exit("Simulation réservée au développement local (APP_ENV=development).")
    admin_url, workspaces = check_settings(settings)

    print("==> Base « client » de démonstration et dépôt dbt local")
    password = demo.prepare_source(admin_url)
    workspace = demo.prepare_workspace(workspaces)
    print(f"  ✓ schéma {demo.SCHEMA}, table stg_orders, rôle {demo.READER} en lecture seule")
    print(f"  ✓ {workspace} : fct_orders lit amount_eur, que la source a renommée amount")

    print("==> Votre tenant : pipeline, source, clé d'ingestion")
    tenant_id, user_id = find_member(admin_url, args.email, args.tenant)
    db = Database(settings.database_url, min_size=1, max_size=2)
    await db.open()
    try:
        store = SecretStore(db, key_provider_from_settings(settings))
        await demo.prepare_tenant(db, store, tenant_id, user_id, admin_url, password)
        key = await ingestion_key(db, tenant_id, user_id)
    finally:
        await db.close()
    print(f"  ✓ pipeline « {demo.PIPELINE_NAME} », source « {demo.CONNECTOR} »")
    print(f"  ✓ compte de service {SERVICE_ACCOUNT}, clé valable 24 h")

    print("==> Échec du run envoyé à l'API, comme le ferait l'orchestrateur")
    try:
        result = send_failure(args.api_url, key)
    except httpx.HTTPError as exc:
        sys.exit(f"API injoignable ({exc}) : lancez les services avec `make dev`, puis relancez.")
    incident = result.get("incident_id")
    print(f"  ✓ incident {incident}")
    print()
    print(f"Suivre la réparation : http://localhost:3000/incidents/{incident}")


if __name__ == "__main__":
    asyncio.run(main())
