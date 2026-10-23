"""Point d'entrée du worker : `uvicorn autorepair_worker.main:app --port 8001`."""

import inngest.fast_api
from fastapi import FastAPI

from autorepair_core import get_settings
from autorepair_core.logging import configure_logging
from autorepair_worker.client import inngest_client
from autorepair_worker.functions import functions

configure_logging(get_settings().log_level)

app = FastAPI(title="autorepair-worker", docs_url=None, redoc_url=None)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


inngest.fast_api.serve(app, inngest_client, functions)
