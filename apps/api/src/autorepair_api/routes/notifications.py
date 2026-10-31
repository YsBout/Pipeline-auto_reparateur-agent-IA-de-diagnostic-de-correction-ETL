"""Canaux de notification du tenant (F-32) : e-mail et Slack, par gravité et par pipeline."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from autorepair_api.deps import DbDep, IdentityDep, require
from autorepair_core.notifications import service as notifications
from autorepair_core.notifications.service import Channel, ChannelCreate, ChannelUpdate
from autorepair_core.secrets import SecretStore
from autorepair_core.tenancy.models import Actor, TenantMembership
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(prefix="/tenants/{tenant_id}/notification-channels", tags=["notifications"])

ManagePolicies = Annotated[TenantMembership, Depends(require(Permission.POLICIES_MANAGE))]


def _secrets(request: Request) -> SecretStore:
    store: SecretStore | None = request.app.state.secrets
    if store is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "coffre de secrets non configuré")
    return store


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_channel(
    tenant_id: UUID,
    body: ChannelCreate,
    membership: ManagePolicies,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
) -> Channel:
    """Le canal reçoit les événements à venir, pas l'historique. L'URL Slack va au coffre."""
    try:
        return await notifications.create_channel(
            db, _secrets(request), tenant_id, Actor(type="user", id=identity.user_id), body
        )
    except notifications.ChannelError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.patch("/{channel_id}")
async def update_channel(
    tenant_id: UUID,
    channel_id: UUID,
    body: ChannelUpdate,
    membership: ManagePolicies,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
) -> Channel:
    """Modifie un canal ; sans nouvelle URL Slack, l'ancienne est gardée."""
    try:
        return await notifications.update_channel(
            db, _secrets(request), tenant_id, Actor(type="user", id=identity.user_id),
            channel_id, body,
        )  # fmt: skip
    except notifications.ChannelError as exc:
        code = (
            status.HTTP_404_NOT_FOUND
            if "introuvable" in str(exc)
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(code, str(exc)) from exc


@router.get("")
async def list_channels(
    tenant_id: UUID, membership: ManagePolicies, identity: IdentityDep, db: DbDep
) -> list[Channel]:
    return await notifications.list_channels(db, tenant_id, identity.user_id)


@router.delete("/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_channel(
    tenant_id: UUID,
    channel_id: UUID,
    membership: ManagePolicies,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
) -> Response:
    try:
        await notifications.delete_channel(
            db, _secrets(request), tenant_id, Actor(type="user", id=identity.user_id), channel_id
        )
    except notifications.ChannelError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
