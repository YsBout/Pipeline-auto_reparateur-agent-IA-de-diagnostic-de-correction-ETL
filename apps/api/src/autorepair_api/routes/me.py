from fastapi import APIRouter

from autorepair_api.deps import DbDep, IdentityDep
from autorepair_api.schemas import Assurance, InvitationAccept, InvitationAccepted, Me
from autorepair_core.tenancy import scim, service

router = APIRouter(tags=["compte"])


@router.get("/me")
async def get_me(identity: IdentityDep, db: DbDep) -> Me:
    """Profil de l'appelant et tenants dont il est membre. Crée le profil à la première visite
    et rattache l'utilisateur aux tenants dont l'annuaire l'a provisionné (SCIM)."""
    user = await service.ensure_user(db, identity.user_id, identity.email)
    await scim.claim_memberships(db, user.id)
    return Me(
        user=user,
        tenants=await service.list_user_tenants(db, user.id),
        assurance=Assurance(aal=identity.aal, sso=identity.sso),
    )


@router.post("/invitations/accept")
async def accept_invitation(
    body: InvitationAccept, identity: IdentityDep, db: DbDep
) -> InvitationAccepted:
    user = await service.ensure_user(db, identity.user_id, identity.email)
    return InvitationAccepted(tenant_id=await service.accept_invitation(db, user.id, body.token))
