"""Espace d'administration du tenant (F-38) : politique, export et suppression des données."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from autorepair_api.deps import DbDep, IdentityDep, RecentIdentityDep, require
from autorepair_core import administration
from autorepair_core.administration import DeletionStatus, Policy
from autorepair_core.tenancy.models import Actor, TenantMembership
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["administration"])

ManagePolicies = Annotated[TenantMembership, Depends(require(Permission.POLICIES_MANAGE))]
ExportData = Annotated[TenantMembership, Depends(require(Permission.DATA_EXPORT))]
DeleteTenant = Annotated[TenantMembership, Depends(require(Permission.TENANT_DELETE))]


class DeletionRequest(BaseModel):
    confirm_slug: str


@router.get("/policy")
async def get_policy(
    tenant_id: UUID, membership: ManagePolicies, identity: IdentityDep, db: DbDep
) -> Policy:
    return await administration.get_policy(db, tenant_id, identity.user_id)


@router.put("/policy")
async def update_policy(
    tenant_id: UUID,
    body: Policy,
    membership: ManagePolicies,
    identity: RecentIdentityDep,
    db: DbDep,
) -> Policy:
    """Seuil de confiance et rayon d'impact au-delà desquels un correctif n'est pas soumis,
    colonnes sensibles, conservation des échantillons et durées de conservation raccourcies.
    Action sensible : authentification récente exigée."""
    return await administration.update_policy(
        db, tenant_id, Actor(type="user", id=identity.user_id), body
    )


@router.get("/data-export")
async def export_data(
    tenant_id: UUID, membership: ExportData, identity: RecentIdentityDep, db: DbDep
) -> StreamingResponse:
    """Toutes les données du tenant, une ligne JSON par enregistrement, sans secrets.
    Réservé au propriétaire, authentification récente exigée, export journalisé."""
    return StreamingResponse(
        administration.export_data(db, tenant_id, Actor(type="user", id=identity.user_id)),
        media_type="application/x-ndjson",
        headers={"Content-Disposition": f'attachment; filename="autorepair-{tenant_id}.ndjson"'},
    )


@router.post("/deletion", status_code=status.HTTP_202_ACCEPTED)
async def request_deletion(
    tenant_id: UUID,
    body: DeletionRequest,
    membership: DeleteTenant,
    identity: RecentIdentityDep,
    db: DbDep,
) -> DeletionStatus:
    """Programme l'effacement des données dans 7 jours (annulable) et met l'agent en pause.
    Le journal d'audit est conservé 5 ans."""
    try:
        return await administration.request_deletion(
            db, tenant_id, Actor(type="user", id=identity.user_id), body.confirm_slug
        )
    except administration.AdministrationError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.delete("/deletion", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_deletion(
    tenant_id: UUID, membership: DeleteTenant, identity: IdentityDep, db: DbDep
) -> Response:
    """Annule la suppression programmée. L'agent reste en pause jusqu'à sa relance."""
    try:
        await administration.cancel_deletion(db, tenant_id, Actor(type="user", id=identity.user_id))
    except administration.AdministrationError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
