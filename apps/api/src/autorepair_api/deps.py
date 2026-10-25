"""Dépendances FastAPI : base, identité, adhésion au tenant et permissions."""

import time
from collections.abc import Awaitable, Callable
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from autorepair_api.auth import Identity, InvalidTokenError, TokenVerifier
from autorepair_core import observability, ratelimit
from autorepair_core.config import Settings
from autorepair_core.db import Database
from autorepair_core.tenancy import service, service_accounts
from autorepair_core.tenancy.models import ServicePrincipal, TenantMembership
from autorepair_core.tenancy.permissions import Permission

_bearer = HTTPBearer(auto_error=False)
MFA_REQUIRED = "double authentification requise par ce tenant"
SSO_REQUIRED = "connexion SSO requise par ce tenant"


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


async def enforce_rate_limit(
    request: Request, db: Database, tenant_id: UUID, caller: tuple[str, UUID]
) -> None:
    """429 au-delà des limites par appelant (utilisateur ou clé) et par tenant. Point de
    passage de toute requête rattachée à un tenant : ses erreurs portent son identifiant."""
    observability.tag(tenant_id=tenant_id)
    settings: Settings = request.app.state.settings
    kind, caller_id = caller
    per_caller = (
        settings.rate_limit_user_per_minute
        if kind == "user"
        else settings.rate_limit_key_per_minute
    )
    limits = {
        name: limit
        for name, limit in (
            (f"{kind}:{caller_id}", per_caller),
            ("tenant", settings.rate_limit_tenant_per_minute),
        )
        if limit > 0
    }
    decision = await ratelimit.hit(db, tenant_id, limits, window=settings.rate_limit_window_seconds)
    if not decision.allowed:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "trop de requêtes : réessayez plus tard",
            headers={"Retry-After": str(decision.retry_after)},
        )


async def get_membership(
    tenant_id: UUID, identity: IdentityDep, db: DbDep, request: Request
) -> TenantMembership:
    """Adhésion de l'appelant au tenant du chemin. 404 pour un non-membre : on ne révèle rien.
    Les limites de débit ne s'appliquent qu'aux membres : un tiers ne peut pas les épuiser."""
    membership = await service.get_membership(db, tenant_id, identity.user_id)
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "tenant introuvable")
    # Exigences de connexion du tenant (F-02), vérifiées sur le jeton lui-même.
    if membership.require_mfa and identity.aal != "aal2":
        raise HTTPException(status.HTTP_403_FORBIDDEN, MFA_REQUIRED)
    if membership.require_sso and not identity.sso:
        raise HTTPException(status.HTTP_403_FORBIDDEN, SSO_REQUIRED)
    await enforce_rate_limit(request, db, tenant_id, ("user", identity.user_id))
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
) -> Callable[
    [HTTPAuthorizationCredentials | None, Database, Request], Awaitable[ServicePrincipal]
]:
    """Appel machine authentifié par une clé d'API portant la permission demandée."""

    async def check(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
        db: DbDep,
        request: Request,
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
        await enforce_rate_limit(request, db, principal.tenant_id, ("key", principal.api_key_id))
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
