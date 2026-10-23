"""Fonctions Inngest : les étapes durables de l'agent (chapitre 4)."""

from typing import Any
from uuid import UUID

import inngest

from autorepair_core.agent import diagnosis
from autorepair_core.events import INCIDENT_OPENED
from autorepair_worker.client import inngest_client
from autorepair_worker.state import get_db


@inngest_client.create_function(
    fn_id="ping",
    trigger=inngest.TriggerEvent(event="autorepair/ping"),
)
async def ping(ctx: inngest.Context) -> dict[str, Any]:
    """Vérifie de bout en bout la chaîne serveur Inngest → worker."""
    return {"pong": True, "received": ctx.event.data}


@inngest_client.create_function(
    fn_id="handle-incident",
    trigger=inngest.TriggerEvent(event=INCIDENT_OPENED),
    retries=3,
)
async def handle_incident(ctx: inngest.Context) -> dict[str, Any]:
    """Graphe de l'agent pour un incident. Étape 2 (qualifier) pour l'instant ; les étapes
    3 à 7 (mémoire, correctif, sandbox, risque, soumission) s'ajouteront ici."""
    try:
        tenant_id = UUID(str(ctx.event.data["tenant_id"]))
        incident_id = UUID(str(ctx.event.data["incident_id"]))
    except (KeyError, ValueError) as exc:
        raise inngest.NonRetriableError("événement d'incident mal formé") from exc

    async def qualify() -> dict[str, Any]:
        result = await diagnosis.qualify_incident(get_db(), tenant_id, incident_id)
        return result.model_dump(mode="json")

    qualified = await ctx.step.run("qualifier", qualify)
    return {"qualification": qualified}


functions = [ping, handle_incident]
