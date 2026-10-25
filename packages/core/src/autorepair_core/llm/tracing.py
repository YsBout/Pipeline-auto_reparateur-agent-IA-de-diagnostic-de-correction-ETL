"""Traces des appels LLM vers Langfuse (chapitre 11) : jetons, coût, latence et sorties
invalides, par tenant, par profil, par tâche et par incident.

Chaque appel enregistré par la passerelle devient une « generation » Langfuse, rattachée à la
trace de son incident (ou à une trace propre hors incident). Par défaut, seules les mesures
partent : le contenu des prompts, déjà masqué selon le niveau du profil, n'est joint que si
`LANGFUSE_CAPTURE_CONTENT` est activé. L'envoi se fait en tâche de fond et ne bloque ni ne
fait échouer l'agent : Langfuse injoignable, l'appel reste mesuré dans `app.llm_calls`.
"""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID, uuid4

import httpx

from autorepair_core.config import Settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class TracedCall:
    call_id: UUID
    tenant_id: UUID
    incident_id: UUID | None
    profile_id: UUID
    provider: str
    model: str
    task: str
    status: str
    prompt_tokens: int
    completion_tokens: int
    cost: float
    latency_ms: int
    error: str | None = None
    messages: list[dict[str, str]] | None = None
    response: str | None = None


class Tracer(Protocol):
    def record(self, call: TracedCall) -> None: ...


def ingestion_batch(call: TracedCall, *, capture_content: bool) -> dict[str, Any]:
    """Lot d'ingestion Langfuse : la trace (incident ou appel isolé) et sa generation."""
    end = datetime.now(UTC)
    start = end - timedelta(milliseconds=call.latency_ms)
    trace_id = str(call.incident_id or call.call_id)
    metadata = {
        "tenant_id": str(call.tenant_id),
        "profile_id": str(call.profile_id),
        "provider": call.provider,
        "status": call.status,
    }
    generation: dict[str, Any] = {
        "id": str(call.call_id),
        "traceId": trace_id,
        "name": call.task,
        "model": call.model,
        "startTime": start.isoformat(),
        "endTime": end.isoformat(),
        "usageDetails": {"input": call.prompt_tokens, "output": call.completion_tokens},
        "costDetails": {"total": call.cost},
        "metadata": metadata,
        "level": "DEFAULT" if call.status == "ok" else "ERROR",
    }
    if call.status != "ok":
        generation["statusMessage"] = call.error or call.status
    if capture_content:
        generation["input"] = call.messages
        generation["output"] = call.response
    trace = {
        "id": trace_id,
        "name": "incident" if call.incident_id else call.task,
        "userId": str(call.tenant_id),
        "tags": [f"tenant:{call.tenant_id}", f"task:{call.task}"],
        "metadata": {"tenant_id": str(call.tenant_id)}
        | ({"incident_id": str(call.incident_id)} if call.incident_id else {}),
    }
    now = end.isoformat()
    return {
        "batch": [
            {"id": str(uuid4()), "type": "trace-create", "timestamp": now, "body": trace},
            {"id": str(uuid4()), "type": "generation-create", "timestamp": now, "body": generation},
        ]
    }


class LangfuseTracer:
    def __init__(
        self,
        host: str,
        public_key: str,
        secret_key: str,
        *,
        capture_content: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=host.rstrip("/"),
            auth=(public_key, secret_key),
            timeout=5,
            transport=transport,
        )
        self._capture = capture_content
        self._pending: set[asyncio.Task[None]] = set()

    def record(self, call: TracedCall) -> None:
        task = asyncio.get_running_loop().create_task(self._send(call))
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _send(self, call: TracedCall) -> None:
        try:
            response = await self._client.post(
                "/api/public/ingestion",
                json=ingestion_batch(call, capture_content=self._capture),
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            log.warning("trace Langfuse non envoyée (%s)", type(exc).__name__)

    async def flush(self) -> None:
        if self._pending:
            await asyncio.gather(*self._pending, return_exceptions=True)

    async def close(self) -> None:
        await self.flush()
        await self._client.aclose()


def tracer_from_settings(settings: Settings) -> LangfuseTracer | None:
    if not settings.langfuse_public_key or settings.langfuse_secret_key is None:
        return None
    return LangfuseTracer(
        settings.langfuse_host,
        settings.langfuse_public_key,
        settings.langfuse_secret_key.get_secret_value(),
        capture_content=settings.langfuse_capture_content,
    )
