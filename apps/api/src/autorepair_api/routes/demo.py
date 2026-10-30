"""Démonstration locale (développement seulement) : une vraie panne dbt, réparée par l'agent."""

import logging
from pathlib import Path
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request, status

from autorepair_api.deps import DbDep, IdentityDep, require
from autorepair_core import demo
from autorepair_core.config import Environment, Settings
from autorepair_core.events import INCIDENT_OPENED, EventPublisher
from autorepair_core.secrets import SecretStore
from autorepair_core.tenancy.models import TenantMembership
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(prefix="/tenants/{tenant_id}/demo", tags=["démonstration"])
logger = logging.getLogger(__name__)

ManageConnectors = Annotated[TenantMembership, Depends(require(Permission.CONNECTORS_MANAGE))]


@router.post("", status_code=status.HTTP_201_CREATED)
async def run_demo(
    tenant_id: UUID,
    membership: ManageConnectors,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
) -> demo.DemoRun:
    """Prépare la base de démonstration, le pipeline et sa source, puis fait échouer un run.

    Développement uniquement : ailleurs, la route n'existe pas (404).
    """
    settings: Settings = request.app.state.settings
    if settings.app_env is not Environment.DEVELOPMENT:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    store: SecretStore | None = request.app.state.secrets
    if store is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "coffre de secrets non configuré")
    if not settings.demo_admin_database_url or not settings.dev_workspaces_dir:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "démonstration non configurée : relancez les services (dev.cmd), "
            "qui renseignent DEMO_ADMIN_DATABASE_URL et DEV_WORKSPACES_DIR dans .env",
        )
    try:
        result = await demo.run_demo(
            db, store, tenant_id, identity.user_id,
            admin_url=settings.demo_admin_database_url,
            workspaces=Path(settings.dev_workspaces_dir),
        )  # fmt: skip
    except psycopg.OperationalError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "PostgreSQL local injoignable : démarrez Supabase (scripts\\autorepair.ps1 db-start)",
        ) from exc
    if result.incident_created and result.incident_id is not None:
        publisher: EventPublisher = request.app.state.publisher
        try:
            await publisher.publish(
                INCIDENT_OPENED,
                {"tenant_id": str(tenant_id), "incident_id": str(result.incident_id)},
            )
        except Exception:
            # L'incident est enregistré : la reprise planifiée le relancera.
            logger.exception("publication de la démonstration impossible")
    return result


@router.delete("")
async def clean_demo(
    tenant_id: UUID,
    membership: ManageConnectors,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
) -> demo.DemoCleanup:
    """Efface la démonstration : pipeline, incidents, correctifs, source, base locale et dépôt
    local. Développement uniquement ; le journal d'audit est conservé."""
    settings: Settings = request.app.state.settings
    if settings.app_env is not Environment.DEVELOPMENT:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    store: SecretStore | None = request.app.state.secrets
    if store is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "coffre de secrets non configuré")
    try:
        return await demo.cleanup(
            db, store, tenant_id, identity.user_id,
            admin_url=settings.demo_admin_database_url,
            workspaces=Path(settings.dev_workspaces_dir) if settings.dev_workspaces_dir else None,
        )  # fmt: skip
    except psycopg.OperationalError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "PostgreSQL local injoignable : démarrez Supabase (scripts\\autorepair.ps1 db-start)",
        ) from exc
