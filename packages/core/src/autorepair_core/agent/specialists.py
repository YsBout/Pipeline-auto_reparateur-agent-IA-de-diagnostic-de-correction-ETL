"""Contrat commun des agents spécialisés (docs/SYSTEME_MULTI_AGENT.md).

Le graphe de l'agent (qualifier, corriger, tester, soumettre) reste le coordinateur : il garde
l'ordre des étapes, les budgets et la validation humaine. Il peut consulter des agents
spécialisés, chacun avec son rôle, ses consignes, son format de réponse et son modèle LLM.

Règles communes, que `consult` applique à tous :
- un agent n'est consulté que s'il est activé dans la politique du tenant (aucun par défaut) ;
- il ne bloque jamais l'incident : désactivé, sans profil, budget épuisé ou réponse invalide,
  `consult` renvoie None avec le motif, et le coordinateur continue comme sans lui ;
- ses appels passent par la passerelle : clés du tenant, niveau d'envoi, masquage, budget de
  l'incident et journal des appels.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from autorepair_core.administration import Policy, SpecialistKey
from autorepair_core.llm.gateway import Gateway, LLMResult
from autorepair_core.llm.profiles import Task
from autorepair_core.privacy.masking import PrivacyLevel


@dataclass(frozen=True)
class Specialist:
    key: SpecialistKey
    label: str
    task: Task


# Agents connus. La politique ne peut activer que ceux-ci (contrainte en base et type Pydantic).
SPECIALISTS: dict[SpecialistKey, Specialist] = {
    "reviewer": Specialist("reviewer", "relecteur", "review"),
    "data_analyst": Specialist("data_analyst", "analyste de données", "data_analysis"),
    # Correcteurs par catégorie : consignes propres à chaque catégorie, même tâche que le
    # correcteur général, pour garder le modèle qui génère déjà les correctifs.
    "category_fixers": Specialist("category_fixers", "correcteurs par catégorie", "fix_generation"),
}


def enabled(policy: Policy, key: SpecialistKey) -> bool:
    return key in policy.specialist_agents


async def consult[T: BaseModel](
    gateway: Gateway | None,
    policy: Policy,
    key: SpecialistKey,
    tenant_id: UUID,
    *,
    instructions: str,
    payload: Callable[[PrivacyLevel], dict[str, Any]],
    schema: type[T],
    incident_id: UUID | None = None,
    trace: list[str] | None = None,
) -> LLMResult[T] | None:
    """Réponse de l'agent `key`, ou None : le coordinateur continue alors sans lui, et `trace`
    reçoit le motif (rien si l'agent est simplement désactivé)."""
    specialist = SPECIALISTS[key]
    if not enabled(policy, key):
        return None
    notes = trace if trace is not None else []
    if gateway is None:
        notes.append(f"{specialist.label} : aucun modèle LLM configuré sur la plateforme")
        return None
    reasons: list[str] = []
    result = await gateway.structured(
        tenant_id,
        specialist.task,
        instructions=instructions,
        payload=payload,
        schema=schema,
        incident_id=incident_id,
        trace=reasons,
    )
    if result is None:
        notes.append(f"{specialist.label} : {' ; '.join(reasons) or 'aucune réponse utilisable'}")
    return result
