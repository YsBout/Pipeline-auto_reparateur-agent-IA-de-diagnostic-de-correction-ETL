"""Dépendances FastAPI : base, identité, adhésion au tenant et permissions."""

import time
from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from autorepair_api.auth import Identity, InvalidTokenError, TokenVerifier
from autorepair_core.db import Database
from autorepair_core.tenancy import service, service_accounts
from autorepair_core.tenancy.models import ServicePrincipal, TenantMembership
from autorepair_core.tenancy.permissions import Permission

_bearer = HTTPBearer(auto_error=False)


def get_db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def get_identity(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Identity:
    if credentials is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "authentification requise",
            headers={"WWW-Authenticate": "Bearer"},
        )
    verifier: TokenVerifier = request.app.state.token_verifier
    try:
        return verifier.verify(credentials.credentials)
    except InvalidTokenError as exc:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "jeton invalide",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


DbDep = Annotated[Database, Depends(get_db)]
IdentityDep = Annotated[Identity, Depends(get_identity)]


async def get_membership(tenant_id: UUID, identity: IdentityDep, db: DbDep) -> TenantMembership:
    """Adhésion de l'appelant au tenant du chemin. 404 pour un non-membre : on ne révèle rien."""
    membership = await service.get_membership(db, tenant_id, identity.user_id)
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "tenant introuvable")
    return membership


MembershipDep = Annotated[TenantMembership, Depends(get_membership)]


def require(permission: Permission) -> Callable[[TenantMembership], Awaitable[TenantMembership]]:
    async def check(membership: MembershipDep) -> TenantMembership:
        if not membership.can(permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"permission requise : {permission}")
        return membership

    return check


def require_service(
    permission: Permission,
) -> Callable[[HTTPAuthorizationCredentials | None, Database], Awaitable[ServicePrincipal]]:
    """Appel machine authentifié par une clé d'API portant la permission demandée."""

    async def check(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
        db: DbDep,
    ) -> ServicePrincipal:
        token = credentials.credentials if credentials else ""
        principal = (
            await service_accounts.authenticate(db, token)
            if service_accounts.looks_like_api_key(token)
            else None
        )
        if principal is None:
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "clé d'API invalide",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not principal.can(permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"permission requise : {permission}")
        return principal

    return check


RECENT_AUTH_SECONDS = 300


def recent_identity(identity: IdentityDep) -> Identity:
    """Action sensible (clé LLM, échantillon brut, export d'audit) : nouvelle authentification
    exigée, c'est-à-dire un jeton émis il y a moins de cinq minutes (chapitre 2)."""
    if time.time() - identity.issued_at > RECENT_AUTH_SECONDS:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "authentification récente requise pour cette action",
            headers={"WWW-Authenticate": 'Bearer error="insufficient_user_authentication"'},
        )
    return identity


RecentIdentityDep = Annotated[Identity, Depends(recent_identity)]
