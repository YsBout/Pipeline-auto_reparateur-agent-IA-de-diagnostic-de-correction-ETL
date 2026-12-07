"""Agent relecteur (docs/SYSTEME_MULTI_AGENT.md, étape 2).

Relit le correctif proposé par le LLM avant la sandbox : traite-t-il la cause du diagnostic, sans
toucher à autre chose, dans un SQL valide ? S'il demande une reprise, ses remarques sont renvoyées
une fois au correcteur. Il ne décide jamais seul : la sandbox, les seuils de la politique et la
validation humaine restent les juges. Désactivé par défaut, jamais bloquant (contrat commun).
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from autorepair_core.administration import Policy
from autorepair_core.agent.assist import grounded
from autorepair_core.agent.specialists import consult
from autorepair_core.fixes.catalogue import Problem
from autorepair_core.fixes.models import FixProposal
from autorepair_core.llm.gateway import Gateway
from autorepair_core.privacy.masking import Masker, PrivacyLevel

MAX_REMARKS = 5
# Une remarque doit citer le correctif : « … », "…" ou `…`.
_QUOTE = re.compile(r"«\s*[^»]+?\s*»|\"[^\"]+\"|`[^`]+`")

REVIEW_INSTRUCTIONS = (
    "Tu es le relecteur d'un agent qui répare des pipelines de données (SQL dbt, Python). "
    "Tu reçois le diagnostic d'une panne, l'erreur et le correctif proposé sous forme de diff. "
    "Vérifie : 1) le correctif traite la cause du diagnostic ; 2) il ne modifie rien d'autre "
    "(logique métier, colonnes, filtres sans rapport) ; 3) le SQL est valide pour PostgreSQL et "
    "dbt, sans balise Markdown ni texte autour ; 4) il n'invente ni table, ni colonne, ni valeur. "
    "Réponds `approve` si le correctif est correct. Sinon `revise`, avec au plus cinq remarques "
    "courtes et actionnables ; chaque remarque cite entre guillemets « … » l'extrait du correctif "
    "qu'elle vise, recopié exactement."
)

Remark = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


class LLMReview(BaseModel):
    verdict: Literal["approve", "revise"]
    remarks: list[Remark] = Field(default_factory=list, max_length=MAX_REMARKS)


@dataclass(frozen=True)
class Review:
    approved: bool
    remarks: tuple[str, ...]
    profile_id: UUID


def review_payload(
    problem: Problem,
    cause: str,
    error: dict[str, str | None],
    proposal: FixProposal,
    sensitive_columns: Sequence[str] = (),
) -> Any:
    """Diagnostic, erreur et diff du correctif ; jamais l'échantillon de données."""

    def build(level: PrivacyLevel) -> dict[str, Any]:
        masker = Masker(sensitive_columns)
        clean = masker.secrets if level == "raw" else masker.text
        return {
            "diagnostic": {
                "categorie": problem.category,
                "sous_categorie": problem.subcategory,
                "cause": masker.text(cause),
            },
            "erreur": {k: clean(v)[-4000:] if v else v for k, v in error.items()},
            "correctif": {
                "resume": proposal.summary,
                "diff": masker.secrets(proposal.diff),
            },
        }

    return build


async def review_fix(
    gateway: Gateway | None,
    policy: Policy,
    tenant_id: UUID,
    incident_id: UUID,
    *,
    problem: Problem,
    cause: str,
    error: dict[str, str | None],
    proposal: FixProposal,
    sensitive_columns: Sequence[str] = (),
    trace: list[str] | None = None,
) -> Review | None:
    """Avis du relecteur, ou None : relecteur désactivé, sans modèle, ou réponse inutilisable.
    Une demande de reprise dont aucune remarque ne cite le correctif est ignorée : le relecteur
    ne peut pas renvoyer un correctif sur la foi d'une remarque inventée."""
    notes = trace if trace is not None else []
    build = review_payload(problem, cause, error, proposal, sensitive_columns)
    result = await consult(
        gateway, policy, "reviewer", tenant_id,
        instructions=REVIEW_INSTRUCTIONS, payload=build, schema=LLMReview,
        incident_id=incident_id, trace=notes,
    )  # fmt: skip
    if result is None:
        return None
    if result.value.verdict == "approve":
        return Review(approved=True, remarks=(), profile_id=result.profile_id)
    # Le texte reçu par le modèle, tel quel (sans échappement JSON), à l'un des niveaux d'envoi.
    source = "\n".join(_texts([build("masked"), build("raw")]))
    remarks = tuple(
        " ".join(r.split())
        for r in result.value.remarks
        if _QUOTE.search(r) and grounded(r, source)
    )
    if not remarks:
        notes.append("relecteur : demande de reprise sans remarque citant le correctif, ignorée")
        return None
    return Review(approved=False, remarks=remarks, profile_id=result.profile_id)


def _texts(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for v in value.values() for t in _texts(v)]
    if isinstance(value, list | tuple):
        return [t for v in value for t in _texts(v)]
    return []
