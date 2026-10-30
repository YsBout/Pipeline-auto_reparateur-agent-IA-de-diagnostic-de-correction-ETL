"""Pannes de l'agent pendant la réparation : visibles sur l'incident, pas seulement dans Inngest.

Une exception dans une étape (sandbox injoignable, dépôt illisible, modèle en erreur) est
notée sur l'incident avec l'étape en cause, puis relancée pour qu'Inngest réessaie. Un arrêt
sans exception (dépôt introuvable, correctif impossible à tester, pas de connexion Git) est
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
    "no_git_connection": "aucune connexion GitHub : la Pull Request n'a pas pu être ouverte",
    "unsupported": "correctif impossible à tester en sandbox",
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
    detail = report.get("error") if isinstance(report, dict) else None
    if message and detail:
        message = f"{message} : {detail}"
    return None if message is None else Masker().text(message)[:MAX_MESSAGE]


async def record(
    db: Database, tenant_id: UUID, incident_id: UUID, step: str, error: BaseException | str
) -> None:
    message = error if isinstance(error, str) else describe(error)
    async with db.tenant(tenant_id) as conn:
        await conn.execute(
            "update app.incidents set agent_error = %s, agent_error_step = %s, "
            "agent_error_at = now() where id = %s",
            (message, step[:100], incident_id),
        )


async def clear(db: Database, tenant_id: UUID, incident_id: UUID, step: str) -> None:
    async with db.tenant(tenant_id) as conn:
        await conn.execute(
            "update app.incidents set agent_error = null, agent_error_step = null, "
            "agent_error_at = null where id = %s and agent_error_step = %s",
            (incident_id, step[:100]),
        )
