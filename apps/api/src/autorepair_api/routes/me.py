from fastapi import APIRouter

from autorepair_api.deps import DbDep, IdentityDep
from autorepair_api.schemas import InvitationAccept, InvitationAccepted, Me
from autorepair_core.tenancy import service

router = APIRouter(tags=["compte"])


@router.get("/me")
async def get_me(identity: IdentityDep, db: DbDep) -> Me:
    """Profil de l'appelant et tenants dont il est membre. Crée le profil à la première visite."""
    user = await service.ensure_user(db, identity.user_id, identity.email)
    return Me(user=user, tenants=await service.list_user_tenants(db, user.id))


@router.post("/invitations/accept")
async def accept_invitation(
    body: InvitationAccept, identity: IdentityDep, db: DbDep
) -> InvitationAccepted:
    user = await service.ensure_user(db, identity.user_id, identity.email)
    return InvitationAccepted(tenant_id=await service.accept_invitation(db, user.id, body.token))
