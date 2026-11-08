"""Point d'entrée du worker : `uvicorn autorepair_worker.main:app --port 8001`."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import inngest.fast_api
from fastapi import FastAPI

from autorepair_core import get_settings
from autorepair_core.db import Database
from autorepair_core.fixes.repository import (
    DevRouting,
    LocalDirectories,
    NoRepository,
    WorkspaceProvider,
)
from autorepair_core.git.github import github_app_from_settings
from autorepair_core.git.hosting import GitHosting
from autorepair_core.llm.gateway import Gateway, LiteLLMClient
from autorepair_core.llm.tracing import tracer_from_settings
from autorepair_core.logging import configure_logging
from autorepair_core.network import is_hosted
from autorepair_core.notifications.senders import HttpSender
from autorepair_core.observability import init_sentry
from autorepair_core.sandbox.runners import runner_from_settings
from autorepair_core.secrets import SecretStore, key_provider_from_settings
from autorepair_core.tenancy.archive import archive_from_settings
from autorepair_worker import state
from autorepair_worker.client import inngest_client
from autorepair_worker.functions import functions

settings = get_settings()
configure_logging(settings.log_level)
init_sentry(settings, "worker")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    db = Database(settings.database_url)
    await db.open()
    github = github_app_from_settings(settings)
    try:
        secrets: SecretStore | None = SecretStore(db, key_provider_from_settings(settings))
    except RuntimeError:
        secrets = None
    # Dépôts lus et Pull Requests ouvertes par l'application GitHub (F-06).
    hosting = GitHosting(db, github) if github is not None else None
    workspaces: WorkspaceProvider = hosting or NoRepository()
    if settings.dev_workspaces_dir and not settings.is_production:
        # Développement : dossiers locaux (la démonstration), à côté de GitHub s'il est configuré.
        local = LocalDirectories(Path(settings.dev_workspaces_dir))
        workspaces = DevRouting(local, hosting) if hosting is not None else local
    # Sans coffre de secrets, ni clé LLM ni connecteur : l'agent reste en mode déterministe.
    tracer = tracer_from_settings(settings)
    gateway = (
        Gateway(db, secrets, LiteLLMClient(public_only=is_hosted(settings)), tracer=tracer)
        if secrets is not None
        else None
    )
    sender = HttpSender(
        email_api_key=settings.email_api_key.get_secret_value() if settings.email_api_key else None,
        email_from=settings.email_from,
    )
    state.set_resources(
        state.Resources(
            db=db,
            gateway=gateway,
            secrets=secrets,
            sender=sender,
            app_url=settings.app_url,
            archive=archive_from_settings(settings),
            workspaces=workspaces,
            sandbox=runner_from_settings(settings),
            submitter=hosting,
        )
    )
    try:
        yield
    finally:
        state.set_resources(None)
        await sender.close()
        if tracer is not None:
            await tracer.close()
        if github is not None:
            await github.close()
        await db.close()


app = FastAPI(title="autorepair-worker", docs_url=None, redoc_url=None, lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


inngest.fast_api.serve(app, inngest_client, functions)
