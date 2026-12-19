import csv
import io
import json
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from autorepair_api.deps import DbDep, IdentityDep, MembershipDep, RecentIdentityDep, require
from autorepair_api.schemas import (
    AuditChainStatus,
    InvitationCreate,
    InvitationCreated,
    MemberStatus,
    MemberUpdate,
    PermissionInfo,
    RoleCreate,
    RoleUpdate,
    TenantCreate,
)
from autorepair_core import metrics
from autorepair_core.notifications.senders import DeliveryError, Sender
from autorepair_core.notifications.service import invitation_message
from autorepair_core.tenancy import archive, audit, service
from autorepair_core.tenancy.models import AuditEvent, Member, Role, TenantMembership
from autorepair_core.tenancy.permissions import OWNER_ONLY, Permission

router = APIRouter(prefix="/tenants", tags=["tenants"])

ManageUsers = Annotated[TenantMembership, Depends(require(Permission.USERS_MANAGE))]
ReadAudit = Annotated[TenantMembership, Depends(require(Permission.AUDIT_READ))]
ExportAudit = Annotated[TenantMembership, Depends(require(Permission.AUDIT_EXPORT))]
ReadMetrics = Annotated[TenantMembership, Depends(require(Permission.METRICS_READ))]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_tenant(body: TenantCreate, identity: IdentityDep, db: DbDep) -> TenantMembership:
    """Crée un tenant dont l'appelant devient propriétaire."""
    user = await service.ensure_user(db, identity.user_id, identity.email)
    tenant = await service.create_tenant(db, user.id, body.name, body.slug)
    membership = await service.get_membership(db, tenant.id, user.id)
    if membership is None:
        raise RuntimeError("adhésion du propriétaire introuvable")
    return membership


@router.get("/{tenant_id}")
async def get_tenant(membership: MembershipDep) -> TenantMembership:
    return membership


@router.get("/{tenant_id}/roles")
async def list_roles(
    tenant_id: UUID, membership: MembershipDep, identity: IdentityDep, db: DbDep
) -> list[Role]:
    return await service.list_roles(db, tenant_id, identity.user_id)


@router.get("/{tenant_id}/permissions")
async def list_permissions(tenant_id: UUID, membership: ManageUsers) -> list[PermissionInfo]:
    """Permissions de base, pour composer un rôle personnalisé. Celles du seul propriétaire ne
    peuvent pas y figurer."""
    return [PermissionInfo(key=p, owner_only=p in OWNER_ONLY) for p in Permission]


@router.post("/{tenant_id}/roles", status_code=status.HTTP_201_CREATED)
async def create_role(
    tenant_id: UUID, body: RoleCreate, membership: ManageUsers, identity: IdentityDep, db: DbDep
) -> Role:
    """Rôle personnalisé (F-01) : jamais plus de permissions que celles de son auteur."""
    return await service.create_role(
        db, tenant_id, identity.user_id, body.key, body.name, frozenset(body.permissions)
    )


@router.patch("/{tenant_id}/roles/{role_key}")
async def update_role(
    tenant_id: UUID,
    role_key: str,
    body: RoleUpdate,
    membership: ManageUsers,
    identity: IdentityDep,
    db: DbDep,
) -> Role:
    return await service.update_role(
        db,
        tenant_id,
        identity.user_id,
        role_key,
        name=body.name,
        permissions=None if body.permissions is None else frozenset(body.permissions),
    )


@router.delete("/{tenant_id}/roles/{role_key}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_role(
    tenant_id: UUID, role_key: str, membership: ManageUsers, identity: IdentityDep, db: DbDep
) -> Response:
    """Seul un rôle personnalisé que plus personne n'a peut être supprimé."""
    await service.delete_role(db, tenant_id, identity.user_id, role_key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{tenant_id}/members")
async def list_members(
    tenant_id: UUID, membership: MembershipDep, identity: IdentityDep, db: DbDep
) -> list[Member]:
    return await service.list_members(db, tenant_id, identity.user_id)


@router.patch("/{tenant_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def update_member(
    tenant_id: UUID,
    user_id: UUID,
    body: MemberUpdate,
    membership: ManageUsers,
    identity: IdentityDep,
    db: DbDep,
) -> Response:
    await service.change_member_role(db, tenant_id, identity.user_id, user_id, body.role)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/{tenant_id}/members/{user_id}/status", status_code=status.HTTP_204_NO_CONTENT)
async def set_member_status(
    tenant_id: UUID,
    user_id: UUID,
    body: MemberStatus,
    membership: ManageUsers,
    identity: IdentityDep,
    db: DbDep,
) -> Response:
    """Suspend ou réactive un membre : suspendu, il garde son rôle mais n'accède plus au tenant."""
    await service.set_member_disabled(db, tenant_id, identity.user_id, user_id, body.disabled)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{tenant_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    tenant_id: UUID, user_id: UUID, membership: ManageUsers, identity: IdentityDep, db: DbDep
) -> Response:
    if not await service.remove_member(db, tenant_id, identity.user_id, user_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "membre introuvable")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{tenant_id}/invitations", status_code=status.HTTP_201_CREATED)
async def create_invitation(
    tenant_id: UUID,
    body: InvitationCreate,
    membership: ManageUsers,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
) -> InvitationCreated:
    """Envoie l'invitation par e-mail si l'e-mail transactionnel est configuré ; sinon, ou en
    cas d'échec, le lien reste à transmettre à la main."""
    invitation, token = await service.create_invitation(
        db, tenant_id, identity.user_id, body.email, body.role
    )
    sender: Sender | None = request.app.state.sender
    emailed = False
    if sender is not None:
        roles = {r.key: r.name for r in await service.list_roles(db, tenant_id, identity.user_id)}
        message = invitation_message(
            membership.tenant.name,
            roles.get(invitation.role_key, invitation.role_key),
            request.app.state.settings.app_url,
            token,
            invitation.expires_at,
        )
        try:
            await sender.email([invitation.email], message)
            emailed = True
        except DeliveryError:
            emailed = False
    return InvitationCreated(invitation=invitation, token=token, emailed=emailed)


@router.get("/{tenant_id}/audit-events")
async def list_audit_events(
    tenant_id: UUID,
    membership: ReadAudit,
    identity: IdentityDep,
    db: DbDep,
    after_seq: Annotated[int, Query(ge=0)] = 0,
    before_seq: Annotated[int | None, Query(ge=1)] = None,
    newest_first: bool = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AuditEvent]:
    """Journal d'audit (F-33). `newest_first` et `before_seq` servent à remonter le temps
    page par page depuis l'événement le plus récent."""
    return await audit.list_events(
        db,
        tenant_id,
        identity.user_id,
        after_seq=after_seq,
        before_seq=before_seq,
        newest_first=newest_first,
        limit=limit,
    )


@router.get("/{tenant_id}/audit-events/verify")
async def verify_audit_chain(tenant_id: UUID, membership: ReadAudit, db: DbDep) -> AuditChainStatus:
    broken = await audit.verify_chain(db, tenant_id)
    return AuditChainStatus(intact=broken is None, first_broken_seq=broken)


@router.get("/{tenant_id}/audit-events/archives")
async def list_audit_archives(
    tenant_id: UUID, membership: ReadAudit, identity: IdentityDep, db: DbDep
) -> list[archive.ArchiveBatch]:
    """Lots du journal copiés vers le stockage verrouillé en écriture (F-33) : séquences,
    objet, empreinte SHA-256 du lot, date de fin de rétention."""
    return await archive.list_archives(db, tenant_id, identity.user_id)


@router.get("/{tenant_id}/audit-events/export")
async def export_audit_events(
    tenant_id: UUID,
    membership: ExportAudit,
    identity: RecentIdentityDep,
    db: DbDep,
    format: Literal["csv", "json"] = "csv",
    since: datetime | None = None,
    until: datetime | None = None,
) -> Response:
    """Export du journal d'audit (F-33), empreintes chaînées comprises. Action sensible :
    authentification récente exigée ; l'export est lui-même journalisé."""
    rows = await audit.export_rows(db, tenant_id, identity.user_id, since=since, until=until)
    broken = await audit.verify_chain(db, tenant_id)
    filename = f"audit-{tenant_id}.{format}"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if format == "json":
        body = {"chain_intact": broken is None, "first_broken_seq": broken, "events": rows}
        return Response(
            json.dumps(body, default=str, ensure_ascii=False),
            media_type="application/json",
            headers=headers,
        )
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=audit.EXPORT_COLUMNS)
    writer.writeheader()
    for row in rows:
        writer.writerow({**row, "data": json.dumps(row["data"], ensure_ascii=False)})
    return Response(buffer.getvalue(), media_type="text/csv; charset=utf-8", headers=headers)


@router.get("/{tenant_id}/dashboard")
async def get_dashboard(
    tenant_id: UUID,
    membership: ReadMetrics,
    identity: IdentityDep,
    db: DbDep,
    days: Annotated[int, Query(ge=1, le=365)] = 30,
) -> metrics.Dashboard:
    """Tableau de bord (F-34) sur la période demandée."""
    return await metrics.dashboard(db, tenant_id, identity.user_id, days)
