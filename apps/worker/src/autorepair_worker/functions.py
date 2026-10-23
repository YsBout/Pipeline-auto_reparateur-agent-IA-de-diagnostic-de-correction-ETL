"""Fonctions Inngest. Les étapes de l'agent (chapitre 4) viendront s'ajouter ici."""

from typing import Any

import inngest

from autorepair_worker.client import inngest_client


@inngest_client.create_function(
    fn_id="ping",
    trigger=inngest.TriggerEvent(event="autorepair/ping"),
)
async def ping(ctx: inngest.Context) -> dict[str, Any]:
    """Vérifie de bout en bout la chaîne serveur Inngest → worker."""
    return {"pong": True, "received": ctx.event.data}


functions = [ping]
