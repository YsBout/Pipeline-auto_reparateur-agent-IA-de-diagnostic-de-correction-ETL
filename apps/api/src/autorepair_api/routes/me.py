from fastapi import APIRouter

from autorepair_api.deps import DbDep, IdentityDep, RecentIdentityDep
from autorepair_api.schemas import (
    AccountDeactivated,
    Assurance,
    InvitationAccept,
    InvitationAccepted,
    Me,
)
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


@router.post("/me/deactivate")
async def deactivate_account(identity: RecentIdentityDep, db: DbDep) -> AccountDeactivated:
    """Désactive le compte de l'appelant : toutes ses adhésions sont suspendues jusqu'à ce qu'un
    administrateur le réactive. Action sensible : authentification récente exigée."""
    return AccountDeactivated(
        memberships=await service.deactivate_own_account(db, identity.user_id)
    )
