"""Point d'entrée de l'API : `uvicorn autorepair_api.main:app`."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from autorepair_api import errors
from autorepair_api.auth import TokenVerifier
from autorepair_api.routes import (
    administration,
    connectors,
    contracts,
    demo,
    events,
    git,
    llm,
    me,
    notifications,
    pipelines,
    scim,
    service_accounts,
    tenants,
    validations,
    webhooks,
)
from autorepair_core import Environment, Settings, get_settings
from autorepair_core.db import Database
from autorepair_core.events import EventPublisher, InngestPublisher, make_inngest_client
from autorepair_core.git.bitbucket import BitbucketClient
from autorepair_core.git.github import GitHubApp, github_app_from_settings
from autorepair_core.git.gitlab import GitLabClient
from autorepair_core.git.hosting import BitbucketFactory, GitHosting, GitLabFactory
from autorepair_core.llm.gateway import LiteLLMClient, LLMClient
from autorepair_core.logging import configure_logging
from autorepair_core.notifications.senders import HttpSender, Sender
from autorepair_core.observability import init_sentry
from autorepair_core.secrets import SecretStore, key_provider_from_settings

API_VERSION = "0.1.0"


class Health(BaseModel):
    status: str
    version: str
    environment: Environment


def create_app(
    settings: Settings | None = None,
    publisher: EventPublisher | None = None,
    github: GitHubApp | None = None,
    llm_client: LLMClient | None = None,
    sender: Sender | None = None,
    gitlab: GitLabFactory = GitLabClient,
    bitbucket: BitbucketFactory = BitbucketClient,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    init_sentry(settings, "api")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(settings.database_url)
        await db.open()
        app.state.db = db
        app.state.github = github or github_app_from_settings(settings)
        # E-mail transactionnel des invitations ; absent, le lien est seulement affiché.
        owned_sender = None
        if sender is None and settings.email_api_key and settings.email_from:
            owned_sender = HttpSender(
                email_api_key=settings.email_api_key.get_secret_value(),
                email_from=settings.email_from,
            )
        app.state.sender = sender or owned_sender
        try:
            app.state.secrets = SecretStore(db, key_provider_from_settings(settings))
        except RuntimeError:
            app.state.secrets = None  # coffre non configuré : routes LLM indisponibles
        app.state.gitlab = gitlab
        app.state.bitbucket = bitbucket
        # Hébergeurs Git des tenants : GitHub (application), GitLab et Bitbucket (jeton au coffre).
        app.state.hosting = GitHosting(db, app.state.github, app.state.secrets, gitlab, bitbucket)
        try:
            yield
        finally:
            if app.state.github is not None:
                await app.state.github.close()
            if owned_sender is not None:
                await owned_sender.close()
            await db.close()

    app = FastAPI(
        title="Pipeline auto-réparateur",
        version=API_VERSION,
        docs_url=None if settings.is_production else "/docs",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.llm_client = llm_client or LiteLLMClient()
    app.state.token_verifier = TokenVerifier(settings)
    app.state.publisher = publisher or InngestPublisher(
        make_inngest_client(settings, "autorepair-api")
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    errors.register(app)
    app.add_exception_handler(
        scim.ScimHttpError,
        lambda request, exc: scim.scim_error_response(exc),
    )

    @app.get("/health", tags=["système"])
    def health() -> Health:
        return Health(status="ok", version=API_VERSION, environment=settings.app_env)

    @app.get(
        "/health/ready",
        tags=["système"],
        responses={503: {"description": "Base de données injoignable"}},
    )
    async def ready(request: Request) -> Health:
        """Sonde de disponibilité externe (chapitre 11) : l'API répond et joint sa base."""
        try:
            async with asyncio.timeout(3), request.app.state.db.anonymous() as conn:
                await conn.execute("select 1")
        except (TimeoutError, psycopg.Error) as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "base injoignable") from exc
        return Health(status="ok", version=API_VERSION, environment=settings.app_env)

    app.include_router(me.router, prefix="/v1")
    app.include_router(tenants.router, prefix="/v1")
    app.include_router(service_accounts.router, prefix="/v1")
    app.include_router(pipelines.router, prefix="/v1")
    app.include_router(events.router, prefix="/v1")
    app.include_router(git.router, prefix="/v1")
    app.include_router(llm.router, prefix="/v1")
    app.include_router(connectors.router, prefix="/v1")
    app.include_router(notifications.router, prefix="/v1")
    app.include_router(validations.router, prefix="/v1")
    app.include_router(webhooks.router, prefix="/v1")
    app.include_router(administration.router, prefix="/v1")
    app.include_router(demo.router, prefix="/v1")
    app.include_router(contracts.router, prefix="/v1")
    app.include_router(scim.router)
    return app


app = create_app()
