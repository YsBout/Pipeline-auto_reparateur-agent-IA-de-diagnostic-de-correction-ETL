"""Espace d'administration du tenant (F-38) : politique, export et suppression des données."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from autorepair_api.deps import DbDep, IdentityDep, RecentIdentityDep, require
from autorepair_core import administration
from autorepair_core.administration import DeletionStatus, Policy
from autorepair_core.tenancy import scim
from autorepair_core.tenancy.models import Actor, TenantMembership
from autorepair_core.tenancy.permissions import Permission
from autorepair_core.tenancy.scim import ScimConfig, ScimEnabled, ScimError

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["administration"])

ManagePolicies = Annotated[TenantMembership, Depends(require(Permission.POLICIES_MANAGE))]
ExportData = Annotated[TenantMembership, Depends(require(Permission.DATA_EXPORT))]
DeleteTenant = Annotated[TenantMembership, Depends(require(Permission.TENANT_DELETE))]
ManageUsers = Annotated[TenantMembership, Depends(require(Permission.USERS_MANAGE))]


class ScimSetup(BaseModel):
    role_key: str = "reader"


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
    Action sensible : authentification récente exigée. Exiger la double authentification ou
    le SSO n'est possible que connecté ainsi : on ne s'enferme pas dehors."""
    if body.require_mfa and not membership.require_mfa and identity.aal != "aal2":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "activez d'abord votre double authentification et reconnectez-vous avec elle",
        )
    if body.require_sso and not membership.require_sso and not identity.sso:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "connectez-vous d'abord par le SSO de votre entreprise"
        )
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


@router.get("/scim")
async def get_scim(
    tenant_id: UUID, membership: ManageUsers, identity: IdentityDep, db: DbDep
) -> ScimConfig | None:
    """Provisionnement SCIM (F-02) : actif ou non, et rôle donné aux membres provisionnés."""
    return await scim.get_config(db, tenant_id, identity.user_id)


@router.put("/scim")
async def enable_scim(
    tenant_id: UUID,
    body: ScimSetup,
    membership: ManageUsers,
    identity: RecentIdentityDep,
    db: DbDep,
) -> ScimEnabled:
    """Émet le jeton SCIM, affiché une seule fois ; un nouveau jeton remplace l'ancien.
    Adresse à donner à l'annuaire : `{API}/scim/v2`."""
    try:
        return await scim.enable(
            db, tenant_id, Actor(type="user", id=identity.user_id), body.role_key
        )
    except ScimError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.delete("/scim", status_code=status.HTTP_204_NO_CONTENT)
async def disable_scim(
    tenant_id: UUID, membership: ManageUsers, identity: RecentIdentityDep, db: DbDep
) -> Response:
    if not await scim.disable(db, tenant_id, Actor(type="user", id=identity.user_id)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "SCIM non activé")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
