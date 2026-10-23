from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from autorepair_api.deps import DbDep, IdentityDep, MembershipDep, require
from autorepair_api.schemas import (
    AuditChainStatus,
    InvitationCreate,
    InvitationCreated,
    MemberUpdate,
    TenantCreate,
)
from autorepair_core.tenancy import audit, service
from autorepair_core.tenancy.models import AuditEvent, Member, Role, TenantMembership
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(prefix="/tenants", tags=["tenants"])

ManageUsers = Annotated[TenantMembership, Depends(require(Permission.USERS_MANAGE))]
ReadAudit = Annotated[TenantMembership, Depends(require(Permission.AUDIT_READ))]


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
) -> InvitationCreated:
    invitation, token = await service.create_invitation(
        db, tenant_id, identity.user_id, body.email, body.role
    )
    return InvitationCreated(invitation=invitation, token=token)


@router.get("/{tenant_id}/audit-events")
async def list_audit_events(
    tenant_id: UUID,
    membership: ReadAudit,
    identity: IdentityDep,
    db: DbDep,
    after_seq: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AuditEvent]:
    return await audit.list_events(
        db, tenant_id, identity.user_id, after_seq=after_seq, limit=limit
    )


@router.get("/{tenant_id}/audit-events/verify")
async def verify_audit_chain(tenant_id: UUID, membership: ReadAudit, db: DbDep) -> AuditChainStatus:
    broken = await audit.verify_chain(db, tenant_id)
    return AuditChainStatus(intact=broken is None, first_broken_seq=broken)
