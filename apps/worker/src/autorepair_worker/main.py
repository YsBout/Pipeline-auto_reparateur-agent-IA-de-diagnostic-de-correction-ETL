"""Point d'entrée du worker : `uvicorn autorepair_worker.main:app --port 8001`."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import inngest.fast_api
from fastapi import FastAPI

from autorepair_core import get_settings
from autorepair_core.db import Database
from autorepair_core.fixes.repository import LocalDirectories, NoRepository, WorkspaceProvider
from autorepair_core.logging import configure_logging
from autorepair_core.sandbox.runners import runner_from_settings
from autorepair_worker import state
from autorepair_worker.client import inngest_client
from autorepair_worker.functions import functions

settings = get_settings()
configure_logging(settings.log_level)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    db = Database(settings.database_url)
    await db.open()
    workspaces: WorkspaceProvider = (
        LocalDirectories(Path(settings.dev_workspaces_dir))
        if settings.dev_workspaces_dir and not settings.is_production
        else NoRepository()
    )
    state.set_resources(
        state.Resources(db=db, workspaces=workspaces, sandbox=runner_from_settings(settings))
    )
    try:
        yield
    finally:
        state.set_resources(None)
        await db.close()


app = FastAPI(title="autorepair-worker", docs_url=None, redoc_url=None, lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


inngest.fast_api.serve(app, inngest_client, functions)
