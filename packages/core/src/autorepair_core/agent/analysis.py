"""Agent analyste de données (docs/SYSTEME_MULTI_AGENT.md, étape 4).

Après le diagnostic, il confronte la cause à l'échantillon de données du run en échec : la
valeur aberrante existe-t-elle vraiment, la colonne a-t-elle bien changé de nom ? Il ne change
jamais la catégorie du diagnostic (le catalogue et les correcteurs en dépendent) : il confirme,
ou met en doute, ce qui abaisse la confiance et renforce l'examen humain. Ses observations
rejoignent les preuves du diagnostic, que le correcteur reçoit.

Données : jamais l'échantillon brut, même si le profil l'autorise ; masqué au plus. Désactivé
par défaut, jamais bloquant (contrat commun), et sans échantillon il n'est pas consulté.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from autorepair_core.administration import Policy
from autorepair_core.agent.assist import grounded
from autorepair_core.agent.specialists import consult, enabled
from autorepair_core.llm.gateway import Gateway
from autorepair_core.privacy.masking import Masker, PrivacyLevel, prepare_sample
from autorepair_core.sandbox.job import SampleTable

MAX_OBSERVATIONS = 5
# Confiance au plus d'un diagnostic mis en doute : en dessous du seuil habituel de soumission.
DOUBTFUL_CONFIDENCE = 0.5

ANALYSIS_INSTRUCTIONS = (
    "Tu es l'analyste de données d'un agent qui répare des pipelines de données. Tu reçois le "
    "diagnostic d'une panne, l'erreur et un échantillon (masqué) des données du run en échec. "
    "Vérifie dans l'échantillon que la cause du diagnostic est réelle : valeur aberrante "
    "présente, colonne réellement absente ou renommée, format réellement reçu, doublons "
    "réellement présents. Réponds `confirmed` si l'échantillon confirme la cause, `doubtful` "
    "s'il la contredit ou ne permet pas de la vérifier. Donne au plus cinq observations courtes "
    "et factuelles ; cite entre guillemets « … » les valeurs ou noms de colonnes de "
    "l'échantillon sur lesquels tu t'appuies, recopiés exactement. N'invente aucune valeur."
)

Observation = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]


class LLMAnalysis(BaseModel):
    verdict: Literal["confirmed", "doubtful"]
    observations: list[Observation] = Field(default_factory=list, max_length=MAX_OBSERVATIONS)


@dataclass(frozen=True)
class Analysis:
    confirmed: bool
    observations: tuple[str, ...]
    profile_id: UUID


def analysis_payload(
    diagnosis: dict[str, Any],
    error: dict[str, str | None],
    tables: dict[str, SampleTable],
    sensitive_columns: Sequence[str] = (),
) -> Any:
    def build(level: PrivacyLevel) -> dict[str, Any]:
        masker = Masker(sensitive_columns)
        # Jamais l'échantillon brut pour l'analyste : masqué au plus.
        sample_level: PrivacyLevel = "masked" if level == "raw" else level
        return {
            "diagnostic": {
                "categorie": diagnosis["category"],
                "sous_categorie": diagnosis["subcategory"],
                "cause": masker.text(diagnosis["cause"]),
                "preuves": {k: masker.text(str(v)) for k, v in diagnosis["evidence"].items()},
            },
            "erreur": {k: masker.text(v)[-4000:] if v else v for k, v in error.items()},
            "echantillon": prepare_sample(
                {n: (t.columns, t.rows) for n, t in tables.items()}, sample_level, masker
            ),
        }

    return build


async def analyze(
    gateway: Gateway | None,
    policy: Policy,
    tenant_id: UUID,
    incident_id: UUID,
    *,
    diagnosis: dict[str, Any],
    error: dict[str, str | None],
    tables: dict[str, SampleTable],
    trace: list[str] | None = None,
) -> Analysis | None:
    """Avis de l'analyste, ou None : désactivé, sans échantillon, sans modèle ou réponse
    inutilisable. Les observations qui citent une valeur absente des données reçues sont
    écartées ; une mise en doute sans observation vérifiable est ignorée."""
    if not enabled(policy, "data_analyst") or not tables:
        return None
    notes = trace if trace is not None else []
    build = analysis_payload(diagnosis, error, tables, policy.sensitive_columns)
    result = await consult(
        gateway, policy, "data_analyst", tenant_id,
        instructions=ANALYSIS_INSTRUCTIONS, payload=build, schema=LLMAnalysis,
        incident_id=incident_id, trace=notes,
    )  # fmt: skip
    if result is None:
        return None
    source = "\n".join(_texts([build("masked"), build("metadata")]))
    observations = tuple(
        " ".join(o.split()) for o in result.value.observations if grounded(o, source)
    )
    confirmed = result.value.verdict == "confirmed"
    if not confirmed and not observations:
        notes.append("analyste : mise en doute sans observation vérifiable, ignorée")
        return None
    return Analysis(confirmed=confirmed, observations=observations, profile_id=result.profile_id)


def _texts(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [t for k, v in value.items() for t in [str(k), *_texts(v)]]
    if isinstance(value, list | tuple):
        return [t for v in value for t in _texts(v)]
    return [str(value)] if value is not None else []
