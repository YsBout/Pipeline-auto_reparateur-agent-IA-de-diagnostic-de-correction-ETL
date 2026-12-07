"""Appels au LLM de l'agent, en dernier recours (chapitre 1) : qualification d'une panne
inconnue (étape 2) et génération d'un correctif hors catalogue (étape 4, F-15).

Tout ce qui part vers le modèle est préparé au niveau d'envoi du profil (F-12) : les secrets
sont toujours retirés, les données masquées par défaut. Toute réponse est contrainte par un
schéma, et un correctif généré passe l'analyse statique avant la sandbox.
"""

import json
import re
from collections.abc import Callable, Sequence
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints

from autorepair_core.agent.category_fixers import CategoryFixer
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

EXPLAIN_INSTRUCTIONS = """\
Explique cette panne de pipeline à une personne qui connaît les données mais pas le code :
ce qui s'est passé, pourquoi, et ce qu'il faut vérifier auprès de la source. Trois à cinq
phrases en français clair, sans jargon inutile. Appuie-toi uniquement sur le diagnostic, les
preuves et l'erreur fournis ; ne cite entre guillemets que des noms ou valeurs qui y figurent
mot pour mot. Ne propose pas de code et ne change ni la cause ni la confiance."""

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


class LLMExplanation(BaseModel):
    explanation: Annotated[str, StringConstraints(min_length=1, max_length=1200)]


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


_QUOTED = re.compile(r"«\s*([^»]+?)\s*»|\"([^\"]+)\"|`([^`]+)`")
_FIGURE = re.compile(r"\d{4,}")


def grounded(text: str, source: str) -> bool:
    """Une explication ne cite que ce qu'elle a reçu : chaque passage entre guillemets et
    chaque nombre d'au moins quatre chiffres doit figurer dans les données transmises."""
    quoted = [next(g for g in m.groups() if g) for m in _QUOTED.finditer(text)]
    figures = _FIGURE.findall(text.replace("\u202f", "").replace("\u00a0", ""))
    return all(fragment in source for fragment in [*quoted, *figures])


def explanation_payload(
    diagnosis: dict[str, Any],
    error: dict[str, str | None],
    sensitive_columns: Sequence[str] = (),
) -> Callable[[PrivacyLevel], dict[str, Any]]:
    """Diagnostic et erreur seulement : l'explication n'a pas besoin des données du run."""

    def build(level: PrivacyLevel) -> dict[str, Any]:
        masker = Masker(sensitive_columns)
        return {
            "diagnostic": {
                "categorie": diagnosis["category"],
                "sous_categorie": diagnosis["subcategory"],
                "cause": masker.text(diagnosis["cause"]),
                "confiance": diagnosis["confidence"],
                "preuves": {k: masker.text(str(v)) for k, v in diagnosis["evidence"].items()},
            },
            "erreur": _error_payload(level, masker, error),
        }

    return build


async def llm_explain(
    gateway: Gateway,
    tenant_id: UUID,
    incident_id: UUID,
    diagnosis: dict[str, Any],
    error: dict[str, str | None],
    sensitive_columns: Sequence[str] = (),
) -> tuple[str, UUID] | None:
    """Explication en langage clair (F-13), ou None : aucun profil affecté à la tâche, réponse
    invalide, ou citation absente des données transmises."""
    build = explanation_payload(diagnosis, error, sensitive_columns)
    result = await gateway.structured(
        tenant_id,
        "explanation",
        instructions=EXPLAIN_INSTRUCTIONS,
        payload=build,
        schema=LLMExplanation,
        incident_id=incident_id,
    )
    if result is None:
        return None
    text = " ".join(result.value.explanation.split())
    # Le modèle a reçu l'un des niveaux d'envoi : ses citations se retrouvent dans l'un d'eux.
    source = json.dumps([build("masked"), build("raw")], ensure_ascii=False)
    if not grounded(text, source):
        return None
    return text, result.profile_id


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
    trace: list[str] | None = None,
    specialist: CategoryFixer | None = None,
) -> FixProposal | None:
    """Correctif proposé par le modèle, ou None ; `trace` reçoit le motif d'un None.
    `specialist` : correcteur de la catégorie de la panne, dont la méthode s'ajoute aux
    consignes générales (docs/SYSTEME_MULTI_AGENT.md, étape 3)."""
    notes = trace if trace is not None else []
    files = relevant_files(problem, workspace)
    if not files:
        cited = ", ".join(
            f"{k} = {v}" for k, v in problem.evidence.items() if k in {"column", "table", "dataset"}
        )
        notes.append(
            f"aucun fichier du dépôt ne correspond aux noms cités par la panne ({cited}) : "
            "le modèle n'a pas été appelé"
            if cited
            else "la panne ne cite aucun modèle, table ni colonne : l'échec vient sans doute "
            "d'ailleurs que du code (clonage du dépôt, connexion à l'entrepôt, configuration) ; "
            "voir le message d'erreur. Le modèle n'a pas été appelé"
        )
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

    instructions = FIX_INSTRUCTIONS
    if specialist is not None:
        instructions += (
            f"\n\nTu es le correcteur spécialisé « {specialist.label} ». {specialist.method}"
        )
    result = await gateway.structured(
        tenant_id, "fix_generation", instructions=instructions, payload=build, schema=LLMFix,
        incident_id=incident_id, trace=notes,
    )  # fmt: skip
    if result is None:
        return None
    if not result.value.files:
        notes.append("le modèle a répondu sans proposer de modification de fichier")
        return None

    directories = {str(PurePosixPath(p).parent) for p in workspace.paths(".sql")}
    changes = []
    for file in result.value.files:
        if file.path in workspace:
            before: str | None = workspace.read(file.path)
        elif file.path.endswith(".sql") and str(PurePosixPath(file.path).parent) in directories:
            before = None
        else:
            notes.append(f"le modèle a proposé un fichier absent du dépôt ({file.path}) : rejeté")
            return None  # chemin inventé : réponse rejetée
        if before != file.content:
            changes.append(FileChange(file.path, before, file.content))
    if not changes:
        notes.append("le modèle a renvoyé les fichiers sans aucune modification")
        return None
    try:
        check_changes(changes)
    except StaticCheckError as exc:
        notes.append(f"correctif du modèle refusé par le contrôle statique : {exc}")
        return None
    return FixProposal(
        rule_id=None,
        form=FixForm.CODE,
        summary=result.value.summary,
        changes=tuple(changes),
        confidence=round(min(result.value.confidence, MAX_FIX_CONFIDENCE) * problem.confidence, 3),
        notes=(
            "Correctif généré par le modèle : à relire avec attention.",
            *([f"Correcteur spécialisé : {specialist.label}."] if specialist else []),
            *result.value.notes,
        ),
        parameters={
            "llm_profile_id": str(result.profile_id),
            "llm_call_id": str(result.call_id),
            **({"specialist": specialist.category} if specialist else {}),
        },
    )
