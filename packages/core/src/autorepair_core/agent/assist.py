"""Appels au LLM de l'agent, en dernier recours (chapitre 1) : qualification d'une panne
inconnue (étape 2) et génération d'un correctif hors catalogue (étape 4, F-15).

Tout ce qui part vers le modèle est préparé au niveau d'envoi du profil (F-12) : les secrets
sont toujours retirés, les données masquées par défaut. Toute réponse est contrainte par un
schéma, et un correctif généré passe l'analyse statique avant la sandbox.
"""

import re
from collections.abc import Callable, Sequence
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from autorepair_core.fixes.catalogue import Problem
from autorepair_core.fixes.models import FixForm, FixProposal
from autorepair_core.fixes.static_check import StaticCheckError, check_changes
from autorepair_core.fixes.workspace import FileChange, Workspace
from autorepair_core.llm.gateway import Gateway
from autorepair_core.privacy.masking import Masker, PrivacyLevel, prepare_sample
from autorepair_core.sandbox.job import SampleTable

MAX_QUALIFICATION_CONFIDENCE = 0.8
MAX_FIX_CONFIDENCE = 0.75
MAX_CODE_CHARACTERS = 60_000
MAX_FILES = 6

CategoryName = Literal[
    "schema", "format", "values", "duplicates", "encoding", "constraint", "unknown"
]

QUALIFY_INSTRUCTIONS = """\
Classe la panne de ce pipeline de données dans la taxonomie : schema (colonne renommée,
ajoutée, supprimée, type changé), format (date ou nombre), values (nulles ou aberrantes),
duplicates, encoding, constraint, ou unknown si rien ne convient. Donne la cause probable en
français clair, une confiance entre 0 et 1, et les éléments de preuve tirés des logs
(colonne, table, valeur…). N'invente rien qui ne figure pas dans les données."""

FIX_INSTRUCTIONS = """\
Propose le correctif minimal du code du pipeline qui répare cette panne, sans changer le
sens des données. Renvoie le contenu complet de chaque fichier modifié (chemins existants
uniquement, ou nouveau fichier SQL dans un dossier existant). Lecture seule : aucune
écriture en base, aucun accès réseau, fichier ou secret. Garde le nom des colonnes de sortie.
Si tu n'es pas sûr, renvoie une liste de fichiers vide."""


class LLMQualification(BaseModel):
    category: CategoryName
    subcategory: Annotated[str, StringConstraints(max_length=60)] | None = None
    cause: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    confidence: float = Field(ge=0, le=1)
    evidence: dict[str, Annotated[str, StringConstraints(max_length=300)]] = Field(
        default_factory=dict
    )


class FileContent(BaseModel):
    path: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    content: Annotated[str, StringConstraints(max_length=MAX_CODE_CHARACTERS)]


class LLMFix(BaseModel):
    summary: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    confidence: float = Field(ge=0, le=1)
    files: list[FileContent] = Field(max_length=MAX_FILES)
    notes: list[Annotated[str, StringConstraints(max_length=300)]] = Field(
        default_factory=list, max_length=5
    )


def _sample_payload(
    tables: dict[str, SampleTable], level: PrivacyLevel, masker: Masker
) -> dict[str, Any]:
    return prepare_sample({n: (t.columns, t.rows) for n, t in tables.items()}, level, masker)


def _error_payload(
    level: PrivacyLevel, masker: Masker, error: dict[str, str | None]
) -> dict[str, Any]:
    clean = (lambda text: masker.secrets(text)) if level == "raw" else masker.text
    return {k: clean(v)[-8000:] if v else v for k, v in error.items()}


def qualification_payload(
    error: dict[str, str | None],
    tables: dict[str, SampleTable],
    sensitive_columns: Sequence[str] = (),
) -> Callable[[PrivacyLevel], dict[str, Any]]:
    def build(level: PrivacyLevel) -> dict[str, Any]:
        masker = Masker(sensitive_columns)
        return {
            "erreur": _error_payload(level, masker, error),
            "echantillon": _sample_payload(tables, level, masker),
        }

    return build


async def llm_qualify(
    gateway: Gateway,
    tenant_id: UUID,
    incident_id: UUID,
    error: dict[str, str | None],
    tables: dict[str, SampleTable],
    sensitive_columns: Sequence[str] = (),
) -> tuple[LLMQualification, UUID] | None:
    result = await gateway.structured(
        tenant_id,
        "qualification",
        instructions=QUALIFY_INSTRUCTIONS,
        payload=qualification_payload(error, tables, sensitive_columns),
        schema=LLMQualification,
        incident_id=incident_id,
    )
    if result is None or result.value.category == "unknown":
        return None
    value = result.value.model_copy(
        update={"confidence": min(result.value.confidence, MAX_QUALIFICATION_CONFIDENCE)}
    )
    return value, result.profile_id


def relevant_files(problem: Problem, workspace: Workspace) -> dict[str, str]:
    """Fichiers transmis au modèle : le modèle concerné, puis les fichiers SQL qui citent les
    noms de la panne. Jamais l'ensemble du dépôt."""
    chosen: dict[str, str] = {}
    if model := workspace.find_model(
        problem.evidence.get("dataset") or problem.evidence.get("table")
    ):
        chosen[model] = workspace.read(model)
    names = {
        str(v).split(".")[-1].strip('"')
        for k, v in problem.evidence.items()
        if k in {"column", "table", "dataset"} and v
    }
    for path in workspace.paths(".sql", ".py"):
        if len(chosen) >= MAX_FILES or sum(map(len, chosen.values())) > MAX_CODE_CHARACTERS:
            break
        text = workspace.read(path)
        if path not in chosen and any(re.search(rf"\b{re.escape(n)}\b", text) for n in names):
            chosen[path] = text
    return chosen


async def llm_fix(
    gateway: Gateway,
    tenant_id: UUID,
    incident_id: UUID,
    *,
    problem: Problem,
    cause: str,
    error: dict[str, str | None],
    workspace: Workspace,
    tables: dict[str, SampleTable],
    feedback: list[str] | None = None,
    sensitive_columns: Sequence[str] = (),
) -> FixProposal | None:
    files = relevant_files(problem, workspace)
    if not files:
        return None

    def build(level: PrivacyLevel) -> dict[str, Any]:
        masker = Masker(sensitive_columns)
        return {
            "diagnostic": {
                "categorie": problem.category,
                "sous_categorie": problem.subcategory,
                "cause": masker.text(cause),
                "preuves": {k: masker.text(str(v)) for k, v in problem.evidence.items()},
            },
            "erreur": _error_payload(level, masker, error),
            "fichiers": {path: masker.secrets(text) for path, text in files.items()},
            "echantillon": _sample_payload(tables, level, masker),
            "echec_de_la_tentative_precedente": feedback or [],
        }

    result = await gateway.structured(
        tenant_id, "fix_generation", instructions=FIX_INSTRUCTIONS, payload=build, schema=LLMFix,
        incident_id=incident_id,
    )  # fmt: skip
    if result is None or not result.value.files:
        return None

    directories = {str(PurePosixPath(p).parent) for p in workspace.paths(".sql")}
    changes = []
    for file in result.value.files:
        if file.path in workspace:
            before: str | None = workspace.read(file.path)
        elif file.path.endswith(".sql") and str(PurePosixPath(file.path).parent) in directories:
            before = None
        else:
            return None  # chemin inventé : réponse rejetée
        if before != file.content:
            changes.append(FileChange(file.path, before, file.content))
    try:
        check_changes(changes)
    except StaticCheckError:
        return None
    return FixProposal(
        rule_id=None,
        form=FixForm.CODE,
        summary=result.value.summary,
        changes=tuple(changes),
        confidence=round(min(result.value.confidence, MAX_FIX_CONFIDENCE) * problem.confidence, 3),
        notes=("Correctif généré par le modèle : à relire avec attention.", *result.value.notes),
        parameters={"llm_profile_id": str(result.profile_id), "llm_call_id": str(result.call_id)},
    )
