"""Événements internes, transportés par Inngest (workflows durables, chapitre 6)."""

import logging
from typing import Any, Protocol

import inngest

from autorepair_core.config import Environment, Settings

INCIDENT_OPENED = "autorepair/incident.opened"
FIX_ROLLBACK = "autorepair/fix.rollback"
FIX_APPLIED = "autorepair/fix.applied"
BENCH_REQUESTED = "autorepair/bench.requested"

logger = logging.getLogger(__name__)


def make_inngest_client(
    settings: Settings,
    app_id: str,
    middleware: list[type[inngest.Middleware]] | None = None,
    *,
    serves_functions: bool = False,
) -> inngest.Inngest:
    """Client Inngest. Hors développement, le mode dev est interdit : il désactive la
    vérification de signature des appels reçus par le worker, que n'importe qui pourrait alors
    déclencher pour n'importe quel tenant. Le worker (`serves_functions`) exige sa clé de
    signature, l'API sa clé d'événements."""
    dev = settings.inngest_dev
    if settings.app_env is not Environment.DEVELOPMENT:
        if dev:
            raise RuntimeError("INNGEST_DEV doit valoir false hors développement")
        if serves_functions and settings.inngest_signing_key is None:
            raise RuntimeError("INNGEST_SIGNING_KEY est requise hors développement")
        if not serves_functions and settings.inngest_event_key is None:
            raise RuntimeError("INNGEST_EVENT_KEY est requise hors développement")
    return inngest.Inngest(
        app_id=app_id,
        middleware=list(middleware or []),
        is_production=not dev,
        api_base_url=settings.inngest_base_url if dev else None,
        event_api_base_url=settings.inngest_base_url if dev else None,
        event_key=settings.inngest_event_key.get_secret_value()
        if settings.inngest_event_key
        else None,
        signing_key=settings.inngest_signing_key.get_secret_value()
        if settings.inngest_signing_key
        else None,
        logger=logging.getLogger(app_id),
    )


class EventPublisher(Protocol):
    async def publish(self, name: str, data: dict[str, Any]) -> None: ...


class InngestPublisher:
    def __init__(self, client: inngest.Inngest) -> None:
        self._client = client

    async def publish(self, name: str, data: dict[str, Any]) -> None:
        await self._client.send(inngest.Event(name=name, data=data))


class RecordingPublisher:
    """Publieur des tests : garde les événements en mémoire."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    async def publish(self, name: str, data: dict[str, Any]) -> None:
        self.events.append((name, data))
