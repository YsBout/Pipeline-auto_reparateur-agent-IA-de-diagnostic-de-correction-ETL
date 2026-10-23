from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from autorepair_api.deps import DbDep, IdentityDep, require
from autorepair_core import validation
from autorepair_core.tenancy.models import TenantMembership
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["validation"])

ReadIncidents = Annotated[TenantMembership, Depends(require(Permission.INCIDENTS_READ))]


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
