from fastapi import APIRouter, Request

from autorepair_api.auth import delete_auth_identity
from autorepair_api.deps import DbDep, IdentityDep, RecentIdentityDep
from autorepair_api.schemas import (
    AccountDeleted,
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


@router.post("/me/delete")
async def delete_account(
    identity: RecentIdentityDep, db: DbDep, request: Request
) -> AccountDeleted:
    """Supprime définitivement le compte de l'appelant. Les tenants dont il est le seul
    propriétaire sont effacés avec leurs données ; il est retiré des autres. Son identité de
    connexion est ensuite effacée. Action sensible : authentification récente exigée."""
    deletion = await service.delete_own_account(db, identity.user_id)
    identity_deleted = await delete_auth_identity(request.app.state.settings, identity.user_id)
    return AccountDeleted(**deletion.model_dump(), identity_deleted=identity_deleted)
