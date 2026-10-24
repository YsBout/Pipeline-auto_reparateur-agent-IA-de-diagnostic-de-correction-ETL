from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field

from autorepair_api.deps import DbDep, IdentityDep, require
from autorepair_core import validation
from autorepair_core.tenancy.models import TenantMembership
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["validation"])

ReadIncidents = Annotated[TenantMembership, Depends(require(Permission.INCIDENTS_READ))]
ApproveFixes = Annotated[TenantMembership, Depends(require(Permission.FIXES_APPROVE))]


class Feedback(BaseModel):
    verdict: validation.Verdict
    comment: str | None = Field(default=None, max_length=2000)


@router.get("/validations/pending")
async def list_pending_validations(
    tenant_id: UUID,
    membership: ReadIncidents,
    identity: IdentityDep,
    db: DbDep,
    pipeline_id: UUID | None = None,
    risk: validation.RiskFilter | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> validation.ValidationQueue:
    """File de validation (F-21) : correctifs soumis en attente de décision, du plus ancien au
    plus récent, avec diagnostic, diff, preuve de test, confiance et rayon d'impact."""
    return await validation.pending_fixes(
        db,
        tenant_id,
        identity.user_id,
        can_decide=membership.can(Permission.FIXES_APPROVE),
        pipeline_id=pipeline_id,
        risk=risk,
        limit=limit,
    )


@router.put("/fixes/{fix_id}/feedback", status_code=status.HTTP_204_NO_CONTENT)
async def give_feedback(
    tenant_id: UUID,
    fix_id: UUID,
    body: Feedback,
    membership: ApproveFixes,
    identity: IdentityDep,
    db: DbDep,
) -> Response:
    """Avis sur un correctif décidé (F-30) : bon, ou mauvais avec un commentaire. Il réordonne
    la mémoire d'incidents et la confiance des règles du catalogue dans le tenant."""
    try:
        await validation.record_feedback(
            db, tenant_id, identity.user_id, fix_id, body.verdict, body.comment
        )
    except validation.FixNotSubmittedError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "correctif pas encore décidé") from exc
    except validation.ValidationError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
