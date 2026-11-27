"""Connexion de GitHub à un tenant (F-06) par son application ; décisions prises dans
l'interface et webhook de l'application."""

import logging
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from autorepair_api.deps import DbDep, IdentityDep, RecentIdentityDep, require
from autorepair_core import Settings
from autorepair_core.events import FIX_APPLIED, EventPublisher
from autorepair_core.git import connections, decisions, webhooks
from autorepair_core.git.check import RepositoryCheck, check_repositories
from autorepair_core.git.connections import InstallationRejectedError
from autorepair_core.git.github import GitHubApp
from autorepair_core.git.hosting import GitHosting
from autorepair_core.pipelines import GitProvider
from autorepair_core.secrets import SecretStore
from autorepair_core.tenancy import service
from autorepair_core.tenancy.models import Actor, TenantMembership
from autorepair_core.tenancy.permissions import Permission
from autorepair_core.validation import (
    AlreadyApprovedError,
    ApprovalOutcome,
    FixNotSubmittedError,
    FourEyesError,
    ValidationError,
)

# Canaux d'une décision prise par un humain connecté ; GitHub décide par son propre webhook.
DecisionChannel = Literal["web", "email"]

router = APIRouter(tags=["dépôts Git"])
logger = logging.getLogger(__name__)

ManageConnectors = Annotated[TenantMembership, Depends(require(Permission.CONNECTORS_MANAGE))]
ApproveFixes = Annotated[TenantMembership, Depends(require(Permission.FIXES_APPROVE))]


class InstallUrl(BaseModel):
    url: str


class GitHubCallback(BaseModel):
    installation_id: int = Field(gt=0)
    code: str = Field(min_length=1, max_length=200)
    state: str = Field(min_length=1, max_length=500)


class GitConnected(BaseModel):
    tenant_id: UUID


class Rejection(BaseModel):
    comment: str = Field(min_length=1, max_length=2000)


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


def _vault(request: Request) -> SecretStore:
    store: SecretStore | None = request.app.state.secrets
    if store is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "coffre de secrets non configuré")
    return store


@router.get("/tenants/{tenant_id}/git/connections")
async def list_git_connections(
    tenant_id: UUID, membership: ManageConnectors, identity: IdentityDep, db: DbDep,
    request: Request,
) -> list[connections.GitConnection]:  # fmt: skip
    """Connexions Git du tenant, avec les dépôts ouverts à l'App (lus chez GitHub)."""
    github: GitHubApp | None = request.app.state.github
    return await connections.list_connections(db, tenant_id, identity.user_id, github)


@router.post("/tenants/{tenant_id}/git/check")
async def check_git_repositories(
    tenant_id: UUID, membership: ManageConnectors, identity: IdentityDep, db: DbDep,
    request: Request, pipeline_id: UUID | None = None,
) -> list[RepositoryCheck]:  # fmt: skip
    """Lit le dépôt de chaque pipeline (ou de `pipeline_id`) comme le fait l'agent : branche,
    révision, nombre de fichiers et de modèles dbt, ou le motif précis d'un échec."""
    return await check_repositories(
        db, tenant_id, identity.user_id, request.app.state.workspaces, pipeline_id
    )


@router.delete(
    "/tenants/{tenant_id}/git/connections/{provider}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_git_connection(
    tenant_id: UUID, provider: GitProvider, membership: ManageConnectors,
    identity: RecentIdentityDep, db: DbDep,
) -> Response:  # fmt: skip
    """Détache l'installation : l'agent ne lit plus ni n'écrit dans ces dépôts. Pour retirer
    l'App elle-même, la désinstaller aussi chez GitHub."""
    try:
        await connections.disconnect(
            db, tenant_id, Actor(type="user", id=identity.user_id), provider
        )
    except connections.GitConnectionNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "connexion introuvable") from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/webhooks/github", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook(
    request: Request,
    db: DbDep,
    x_github_event: Annotated[str, Header()],
    x_hub_signature_256: Annotated[str | None, Header()] = None,
) -> dict[str, str]:
    """Webhook de l'application GitHub : fusion ou fermeture d'une Pull Request de l'agent,
    désinstallation. Authentifié par la signature HMAC du corps."""
    settings: Settings = request.app.state.settings
    body = await request.body()
    if settings.github_webhook_secret is None or not webhooks.valid_signature(
        settings.github_webhook_secret.get_secret_value(), body, x_hub_signature_256
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "signature invalide")
    result, approved = await webhooks.handle_with_fix(db, x_github_event, await request.json())
    if approved is not None:
        await _announce_applied(request, *approved)
    return {"result": result}


async def _announce_applied(request: Request, tenant_id: UUID, fix_id: UUID) -> None:
    """Correctif fusionné : le worker relance le pipeline pour le vérifier (F-25)."""
    publisher: EventPublisher = request.app.state.publisher
    try:
        await publisher.publish(FIX_APPLIED, {"tenant_id": str(tenant_id), "fix_id": str(fix_id)})
    except Exception:
        logger.exception("publication de la relance impossible pour %s", fix_id)


class Approval(BaseModel):
    # « awaiting_second_approval » : approbation enregistrée, un second validateur est requis.
    outcome: ApprovalOutcome


@router.post("/tenants/{tenant_id}/fixes/{fix_id}/approve")
async def approve_fix(
    tenant_id: UUID,
    fix_id: UUID,
    membership: ApproveFixes,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
    channel: DecisionChannel = "web",
) -> Approval:
    """Approuve un correctif soumis : sa Pull Request est fusionnée (F-23, F-25), sauf s'il
    exige un second validateur (F-24). Sans Pull Request (dépôt local, politique du tenant), la
    décision est seulement enregistrée. `channel=email` quand la décision suit le lien de
    l'e-mail de notification."""
    hosting: GitHosting = request.app.state.hosting
    try:
        outcome = await decisions.approve(db, hosting, tenant_id, identity.user_id, fix_id, channel)
        if outcome == "approved":
            await _announce_applied(request, tenant_id, fix_id)
    except FixNotSubmittedError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "correctif non soumis ou déjà décidé"
        ) from exc
    except (FourEyesError, AlreadyApprovedError) as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except ValidationError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return Approval(outcome=outcome)


@router.post("/tenants/{tenant_id}/fixes/{fix_id}/reject", status_code=status.HTTP_204_NO_CONTENT)
async def reject_fix(
    tenant_id: UUID,
    fix_id: UUID,
    body: Rejection,
    membership: ApproveFixes,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
    channel: DecisionChannel = "web",
) -> Response:
    """Rejette un correctif soumis, commentaire obligatoire : la Pull Request, s'il en a une,
    est fermée."""
    hosting: GitHosting = request.app.state.hosting
    try:
        await decisions.reject(
            db, hosting, tenant_id, identity.user_id, fix_id, body.comment, channel
        )
    except FixNotSubmittedError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "correctif non soumis ou déjà décidé"
        ) from exc
    except ValidationError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)
