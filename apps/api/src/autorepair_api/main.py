"""Point d'entrée de l'API : `uvicorn autorepair_api.main:app`."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from autorepair_core import Environment, get_settings
from autorepair_core.logging import configure_logging

API_VERSION = "0.1.0"


class Health(BaseModel):
    status: str
    version: str
    environment: Environment


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="Pipeline auto-réparateur",
        version=API_VERSION,
        docs_url=None if settings.is_production else "/docs",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/health", tags=["système"])
    def health() -> Health:
        return Health(status="ok", version=API_VERSION, environment=settings.app_env)

    return app


app = create_app()
