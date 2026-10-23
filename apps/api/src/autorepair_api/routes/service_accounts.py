from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status

from autorepair_api.deps import DbDep, IdentityDep, require
from autorepair_api.schemas import ApiKeyCreate, ApiKeyCreated, ServiceAccountCreate
from autorepair_core.tenancy import service_accounts
from autorepair_core.tenancy.models import ApiKey, ServiceAccount, TenantMembership
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(prefix="/tenants/{tenant_id}/service-accounts", tags=["comptes de service"])

ManageUsers = Annotated[TenantMembership, Depends(require(Permission.USERS_MANAGE))]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_service_account(
    tenant_id: UUID,
    body: ServiceAccountCreate,
    membership: ManageUsers,
    identity: IdentityDep,
    db: DbDep,
) -> ServiceAccount:
    return await service_accounts.create_service_account(
        db, tenant_id, identity.user_id, body.name, body.permissions
    )


@router.get("")
async def list_service_accounts(
    tenant_id: UUID, membership: ManageUsers, identity: IdentityDep, db: DbDep
) -> list[ServiceAccount]:
    return await service_accounts.list_service_accounts(db, tenant_id, identity.user_id)


@router.delete("/{service_account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def disable_service_account(
    tenant_id: UUID,
    service_account_id: UUID,
    membership: ManageUsers,
    identity: IdentityDep,
    db: DbDep,
) -> Response:
    await service_accounts.disable_service_account(
        db, tenant_id, identity.user_id, service_account_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{service_account_id}/keys", status_code=status.HTTP_201_CREATED)
async def create_api_key(
    tenant_id: UUID,
    service_account_id: UUID,
    body: ApiKeyCreate,
    membership: ManageUsers,
    identity: IdentityDep,
    db: DbDep,
) -> ApiKeyCreated:
    api_key, raw = await service_accounts.create_api_key(
        db, tenant_id, identity.user_id, service_account_id, timedelta(days=body.expires_in_days)
    )
    return ApiKeyCreated(api_key=api_key, key=raw)


@router.get("/{service_account_id}/keys")
async def list_api_keys(
    tenant_id: UUID,
    service_account_id: UUID,
    membership: ManageUsers,
    identity: IdentityDep,
    db: DbDep,
) -> list[ApiKey]:
    return await service_accounts.list_api_keys(db, tenant_id, identity.user_id, service_account_id)


@router.delete("/{service_account_id}/keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_api_key(
    tenant_id: UUID,
    service_account_id: UUID,
    key_id: UUID,
    membership: ManageUsers,
    identity: IdentityDep,
    db: DbDep,
) -> Response:
    if not await service_accounts.revoke_api_key(db, tenant_id, identity.user_id, key_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "clé introuvable ou déjà révoquée")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
