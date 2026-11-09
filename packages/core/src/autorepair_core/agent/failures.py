"""Pannes de l'agent pendant la réparation : visibles sur l'incident, pas seulement dans Inngest.

Une exception dans une étape (sandbox injoignable, dépôt illisible, modèle en erreur) est
notée sur l'incident avec l'étape en cause, puis relancée pour qu'Inngest réessaie. Un arrêt
sans exception (dépôt introuvable, correctif impossible à tester) est
noté de même. La note disparaît dès que l'étape réussit. Le message passe par le masqueur :
il peut citer une valeur (un log, une chaîne de connexion).
"""

from typing import Any
from uuid import UUID

from autorepair_core.db import Database
from autorepair_core.privacy.masking import Masker

MAX_MESSAGE = 2000

# Étapes terminées sans exception, mais qui arrêtent la réparation.
_BLOCKING = {
    "no_repository": "dépôt du pipeline introuvable : vérifiez le dépôt indiqué sur le pipeline",
    "unsupported": "correctif impossible à tester en sandbox",
    # Panne hors de portée de l'agent (authentification, réseau, infrastructure) : sans
    # explication, l'incident semblait bloqué au diagnostic.
    "no_catalogue_fix": (
        "aucun correctif connu pour cette panne (ni règle du catalogue, ni correctif déjà "
        "validé, ni proposition du LLM) : à traiter par un humain"
    ),
    "no_llm_fix": "le LLM n'a pas proposé d'autre correctif : à traiter par un humain",
    "no_llm": "aucun LLM configuré pour proposer un autre correctif : à traiter par un humain",
    # L'agent n'a rien fait : sans note, l'incident semblait bloqué à l'étape en cours.
    "agent_paused": (
        "agent en pause : arrêt d'urgence du tenant ou pause du pipeline (Administration > "
        "Agent et pipelines), ou pause de cet incident ; levez la pause puis relancez l'agent"
    ),
    "observation_only": (
        "pipeline au niveau « Observation » : l'agent diagnostique sans proposer de correctif "
        "(Administration > Agent et pipelines)"
    ),
}


def describe(exc: BaseException) -> str:
    text = f"{type(exc).__name__} : {exc}".strip().rstrip(":").strip()
    return Masker().text(text)[:MAX_MESSAGE]


def blocking(result: Any) -> str | None:
    """Motif d'arrêt d'une étape terminée sans exception, ou None."""
    if not isinstance(result, dict):
        return None
    message = _BLOCKING.get(str(result.get("outcome")))
    report = result.get("report")
    detail = report.get("error") if isinstance(report, dict) else result.get("detail")
    if message and detail:
        message = f"{message} : {detail}"
    return None if message is None else Masker().text(message)[:MAX_MESSAGE]


async def record(
    db: Database, tenant_id: UUID, incident_id: UUID, step: str, error: BaseException | str
) -> None:
    """Une exception est passagère (l'agent retente l'étape) ; un motif d'arrêt (texte de
    `blocking`) est définitif : il faut une action humaine, puis relancer l'agent."""
    final = isinstance(error, str)
    message = error if isinstance(error, str) else describe(error)
    async with db.tenant(tenant_id) as conn:
        await conn.execute(
            "update app.incidents set agent_error = %s, agent_error_step = %s, "
            "agent_error_at = now(), agent_error_final = %s where id = %s",
            (message, step[:100], final, incident_id),
        )


async def clear(db: Database, tenant_id: UUID, incident_id: UUID, step: str) -> None:
    async with db.tenant(tenant_id) as conn:
        await conn.execute(
            "update app.incidents set agent_error = null, agent_error_step = null, "
            "agent_error_at = null, agent_error_final = false "
            "where id = %s and agent_error_step = %s",
            (incident_id, step[:100]),
        )
