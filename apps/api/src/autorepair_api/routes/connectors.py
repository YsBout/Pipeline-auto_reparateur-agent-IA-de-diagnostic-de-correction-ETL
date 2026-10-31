"""Connecteurs d'orchestrateurs et de sources (F-03, F-07)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel

from autorepair_api.deps import DbDep, IdentityDep, RecentIdentityDep, require
from autorepair_core.connectors import service as connectors
from autorepair_core.connectors.service import Connector, ConnectorCreate, ConnectorUpdate, Health
from autorepair_core.secrets import SecretStore
from autorepair_core.tenancy.models import Actor, TenantMembership
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["connecteurs"])

ManageConnectors = Annotated[TenantMembership, Depends(require(Permission.CONNECTORS_MANAGE))]


class PipelineConnector(BaseModel):
    connector_id: UUID | None


class HealthReport(BaseModel):
    health: Health


def _secrets(request: Request) -> SecretStore:
    store: SecretStore | None = request.app.state.secrets
    if store is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "coffre de secrets non configuré")
    return store


@router.post("/connectors", status_code=status.HTTP_201_CREATED)
async def create_connector(
    tenant_id: UUID, body: ConnectorCreate, membership: ManageConnectors,
    identity: RecentIdentityDep, db: DbDep, request: Request,
) -> Connector:  # fmt: skip
    """Crée un connecteur ; son secret va au coffre et n'est jamais réaffiché."""
    try:
        return await connectors.create_connector(
            db, _secrets(request), tenant_id, Actor(type="user", id=identity.user_id),
            kind=body.kind, name=body.name, config=body.config, secret=body.secret,
        )  # fmt: skip
    except (connectors.ConnectorError, ValueError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)[:300]) from exc


@router.patch("/connectors/{connector_id}")
async def update_connector(
    tenant_id: UUID, connector_id: UUID, body: ConnectorUpdate, membership: ManageConnectors,
    identity: RecentIdentityDep, db: DbDep, request: Request,
) -> Connector:  # fmt: skip
    """Modifie un connecteur ; sans nouveau secret, l'ancien est gardé."""
    try:
        return await connectors.update_connector(
            db, _secrets(request), tenant_id, Actor(type="user", id=identity.user_id),
            connector_id, name=body.name, config=body.config, secret=body.secret,
        )  # fmt: skip
    except connectors.ConnectorNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "connecteur introuvable") from exc
    except (connectors.ConnectorError, ValueError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)[:300]) from exc


@router.get("/connectors")
async def list_connectors(
    tenant_id: UUID, membership: ManageConnectors, identity: IdentityDep, db: DbDep
) -> list[Connector]:
    return await connectors.list_connectors(db, tenant_id, identity.user_id)


@router.post("/connectors/{connector_id}/check")
async def check_connector(
    tenant_id: UUID, connector_id: UUID, membership: ManageConnectors, db: DbDep, request: Request
) -> HealthReport:
    """Sonde de santé à la demande : connexion et identifiants."""
    try:
        return HealthReport(
            health=await connectors.check_connector(db, _secrets(request), tenant_id, connector_id)
        )
    except connectors.ConnectorNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "connecteur introuvable") from exc


@router.delete("/connectors/{connector_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connector(
    tenant_id: UUID,
    connector_id: UUID,
    membership: ManageConnectors,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
) -> Response:
    try:
        await connectors.delete_connector(
            db, _secrets(request), tenant_id, Actor(type="user", id=identity.user_id), connector_id
        )
    except connectors.ConnectorNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "connecteur introuvable") from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/pipelines/{pipeline_id}/connector", status_code=status.HTTP_204_NO_CONTENT)
async def attach_pipeline(
    tenant_id: UUID,
    pipeline_id: UUID,
    body: PipelineConnector,
    membership: ManageConnectors,
    identity: IdentityDep,
    db: DbDep,
) -> Response:
    """Rattache un pipeline à son orchestrateur : scrutation des runs et relance après correctif."""
    try:
        await connectors.attach_pipeline(
            db, tenant_id, Actor(type="user", id=identity.user_id), pipeline_id, body.connector_id
        )
    except connectors.ConnectorNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "pipeline introuvable") from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/pipelines/{pipeline_id}/source", status_code=status.HTTP_204_NO_CONTENT)
async def attach_source(
    tenant_id: UUID,
    pipeline_id: UUID,
    body: PipelineConnector,
    membership: ManageConnectors,
    identity: IdentityDep,
    db: DbDep,
) -> Response:
    """Rattache la source en lecture seule où l'agent lit un échantillon des données (F-07)."""
    try:
        await connectors.attach_source(
            db, tenant_id, Actor(type="user", id=identity.user_id), pipeline_id, body.connector_id
        )
    except connectors.ConnectorNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "pipeline introuvable") from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
