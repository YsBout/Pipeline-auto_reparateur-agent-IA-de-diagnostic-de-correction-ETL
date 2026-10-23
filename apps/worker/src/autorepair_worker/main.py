"""Point d'entrée du worker : `uvicorn autorepair_worker.main:app --port 8001`."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import inngest.fast_api
from fastapi import FastAPI

from autorepair_core import get_settings
from autorepair_core.db import Database
from autorepair_core.logging import configure_logging
from autorepair_worker import state
from autorepair_worker.client import inngest_client
from autorepair_worker.functions import functions

settings = get_settings()
configure_logging(settings.log_level)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    db = Database(settings.database_url)
    await db.open()
    state.set_db(db)
    try:
        yield
    finally:
        state.set_db(None)
        await db.close()


app = FastAPI(title="autorepair-worker", docs_url=None, redoc_url=None, lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


inngest.fast_api.serve(app, inngest_client, functions)
