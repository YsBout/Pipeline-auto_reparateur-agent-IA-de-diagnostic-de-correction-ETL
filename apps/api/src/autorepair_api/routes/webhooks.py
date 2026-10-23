"""Webhooks sortants du tenant (F-35) : événements signés vers les systèmes du client."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel

from autorepair_api.deps import DbDep, IdentityDep, require
from autorepair_core.notifications import webhooks
from autorepair_core.notifications.webhooks import (
    CreatedEndpoint,
    Delivery,
    Endpoint,
    EndpointCreate,
)
from autorepair_core.secrets import SecretStore
from autorepair_core.tenancy.models import Actor, TenantMembership
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(prefix="/tenants/{tenant_id}/webhooks", tags=["webhooks"])

ManageConnectors = Annotated[TenantMembership, Depends(require(Permission.CONNECTORS_MANAGE))]


class EndpointUpdate(BaseModel):
    enabled: bool


def _secrets(request: Request) -> SecretStore:
    store: SecretStore | None = request.app.state.secrets
    if store is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "coffre de secrets non configuré")
    return store


@router.get("/events")
async def list_events(tenant_id: UUID, membership: ManageConnectors) -> list[str]:
    """Événements qu'un webhook peut suivre."""
    return list(webhooks.EVENTS)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_endpoint(
    tenant_id: UUID,
    body: EndpointCreate,
    membership: ManageConnectors,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
) -> CreatedEndpoint:
    """Le secret de signature n'est affiché qu'ici. L'endpoint reçoit les événements à venir,
    signés (en-tête `X-Autorepair-Signature: t=…,v1=HMAC-SHA256(secret, "t.corps")`)."""
    try:
        return await webhooks.create_endpoint(
            db, _secrets(request), tenant_id, Actor(type="user", id=identity.user_id), body
        )
    except webhooks.WebhookError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.get("")
async def list_endpoints(
    tenant_id: UUID, membership: ManageConnectors, identity: IdentityDep, db: DbDep
) -> list[Endpoint]:
    return await webhooks.list_endpoints(db, tenant_id, identity.user_id)


@router.patch("/{endpoint_id}")
async def update_endpoint(
    tenant_id: UUID,
    endpoint_id: UUID,
    body: EndpointUpdate,
    membership: ManageConnectors,
    identity: IdentityDep,
    db: DbDep,
) -> Endpoint:
    """Suspend ou réactive l'endpoint. Réactivé, il repart des prochains événements."""
    try:
        return await webhooks.set_enabled(
            db, tenant_id, Actor(type="user", id=identity.user_id), endpoint_id, body.enabled
        )
    except webhooks.WebhookError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc


@router.delete("/{endpoint_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_endpoint(
    tenant_id: UUID,
    endpoint_id: UUID,
    membership: ManageConnectors,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
) -> Response:
    try:
        await webhooks.delete_endpoint(
            db, _secrets(request), tenant_id, Actor(type="user", id=identity.user_id), endpoint_id
        )
    except webhooks.WebhookError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{endpoint_id}/deliveries")
async def list_deliveries(
    tenant_id: UUID,
    endpoint_id: UUID,
    membership: ManageConnectors,
    identity: IdentityDep,
    db: DbDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[Delivery]:
    """Dernières livraisons : événement, statut, code HTTP reçu, erreur."""
    return await webhooks.list_deliveries(db, tenant_id, identity.user_id, endpoint_id, limit)
