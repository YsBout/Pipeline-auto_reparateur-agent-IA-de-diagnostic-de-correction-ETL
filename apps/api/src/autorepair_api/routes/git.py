"""Connexion de l'application GitHub à un tenant (F-06)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from autorepair_api.deps import DbDep, IdentityDep, require
from autorepair_core import Settings
from autorepair_core.git import connections
from autorepair_core.git.connections import InstallationRejectedError
from autorepair_core.git.github import GitHubApp
from autorepair_core.tenancy import service
from autorepair_core.tenancy.models import TenantMembership
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(tags=["dépôts Git"])

ManageConnectors = Annotated[TenantMembership, Depends(require(Permission.CONNECTORS_MANAGE))]


class InstallUrl(BaseModel):
    url: str


class GitHubCallback(BaseModel):
    installation_id: int = Field(gt=0)
    code: str = Field(min_length=1, max_length=200)
    state: str = Field(min_length=1, max_length=500)


class GitConnected(BaseModel):
    tenant_id: UUID


class _GitHubConfig(BaseModel, arbitrary_types_allowed=True):
    github: GitHubApp
    signing_secret: str
    slug: str
    web_url: str


def _configured(request: Request) -> _GitHubConfig:
    settings: Settings = request.app.state.settings
    github: GitHubApp | None = request.app.state.github
    if github is None or not settings.github_app_slug or settings.app_signing_secret is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "application GitHub non configurée"
        )
    return _GitHubConfig(
        github=github,
        signing_secret=settings.app_signing_secret.get_secret_value(),
        slug=settings.github_app_slug,
        web_url=settings.github_url,
    )


@router.get("/tenants/{tenant_id}/git/github/install-url")
async def github_install_url(
    tenant_id: UUID, membership: ManageConnectors, identity: IdentityDep, request: Request
) -> InstallUrl:
    """Lien d'installation de l'application GitHub : le client choisit le ou les dépôts."""
    config = _configured(request)
    state = connections.sign_state(config.signing_secret, tenant_id, identity.user_id)
    return InstallUrl(url=connections.install_url(config.web_url, config.slug, state))


@router.post("/git/github/callback")
async def github_callback(
    body: GitHubCallback, identity: IdentityDep, db: DbDep, request: Request
) -> GitConnected:
    """Retour de GitHub après installation : l'interface transmet `installation_id`, `code`
    et `state`. L'installation n'est rattachée que si l'utilisateur GitHub y a accès."""
    config = _configured(request)
    try:
        tenant_id = connections.verify_state(config.signing_secret, body.state, identity.user_id)
        # Les droits ont pu changer depuis l'émission du lien : on les revérifie.
        membership = await service.get_membership(db, tenant_id, identity.user_id)
        if membership is None or not membership.can(Permission.CONNECTORS_MANAGE):
            raise InstallationRejectedError("permission connectors:manage requise")
        await connections.connect_installation(
            db,
            config.github,
            signing_secret=config.signing_secret,
            user_id=identity.user_id,
            state=body.state,
            installation_id=body.installation_id,
            code=body.code,
        )
    except InstallationRejectedError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    return GitConnected(tenant_id=tenant_id)
