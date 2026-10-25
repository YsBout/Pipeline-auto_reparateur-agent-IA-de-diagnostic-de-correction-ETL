"""Contrats de données (F-10) : schéma attendu des tables d'un pipeline, dérive détectée."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from autorepair_api.deps import DbDep, IdentityDep, require
from autorepair_core import contracts
from autorepair_core.contracts import Contract, ContractError, Relation
from autorepair_core.secrets import SecretStore
from autorepair_core.tenancy.models import Actor, TenantMembership
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["contrats de données"])

ReadIncidents = Annotated[TenantMembership, Depends(require(Permission.INCIDENTS_READ))]
ManageConnectors = Annotated[TenantMembership, Depends(require(Permission.CONNECTORS_MANAGE))]


class ContractCapture(BaseModel):
    relations: list[Relation] = Field(min_length=1, max_length=50)


class ContractCheck(BaseModel):
    new_drifts: int


def _secrets(request: Request) -> SecretStore:
    store: SecretStore | None = request.app.state.secrets
    if store is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "coffre de secrets non configuré")
    return store


@router.get("/contracts")
async def list_contracts(
    tenant_id: UUID,
    membership: ReadIncidents,
    identity: IdentityDep,
    db: DbDep,
    pipeline_id: UUID | None = None,
) -> list[Contract]:
    return await contracts.list_contracts(db, tenant_id, identity.user_id, pipeline_id)


@router.put("/pipelines/{pipeline_id}/contracts")
async def capture_contracts(
    tenant_id: UUID,
    pipeline_id: UUID,
    body: ContractCapture,
    membership: ManageConnectors,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
) -> list[Contract]:
    """Fige le schéma actuel des tables, lu dans la source PostgreSQL du pipeline."""
    try:
        return await contracts.capture(
            db, _secrets(request), tenant_id, Actor(type="user", id=identity.user_id),
            pipeline_id, list(dict.fromkeys(body.relations)),
        )  # fmt: skip
    except ContractError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


@router.post("/contracts/check")
async def check_contracts(
    tenant_id: UUID, membership: ManageConnectors, db: DbDep, request: Request
) -> ContractCheck:
    """Compare tout de suite les contrats au schéma réel (le worker le fait chaque heure)."""
    return ContractCheck(
        new_drifts=await contracts.check_contracts(db, _secrets(request), tenant_id)
    )


@router.delete("/contracts/{contract_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_contract(
    tenant_id: UUID,
    contract_id: UUID,
    membership: ManageConnectors,
    identity: IdentityDep,
    db: DbDep,
) -> Response:
    actor = Actor(type="user", id=identity.user_id)
    if not await contracts.delete_contract(db, tenant_id, actor, contract_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "contrat introuvable")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
