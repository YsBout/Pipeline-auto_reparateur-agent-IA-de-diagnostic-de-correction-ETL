"""Catalogue des correctifs déterministes (F-14), essayé avant tout appel au LLM.

Chaque règle part d'un diagnostic et d'une copie en lecture seule du dépôt, et propose des
modifications de fichiers. Une règle qui ne sait pas où intervenir avec certitude s'abstient :
le cas part alors vers la mémoire, le LLM ou un humain.
"""

import difflib
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from typing import Any

from sqlglot import exp

from autorepair_core.fixes import sql
from autorepair_core.fixes.models import FixContext, FixForm, FixProposal
from autorepair_core.fixes.workspace import FileChange, Workspace

CODE_SUFFIXES = (".py",)
MAPPING_SUFFIXES = (".yml", ".yaml")


@dataclass(frozen=True)
class Problem:
    """Ce qu'une règle a besoin de savoir du diagnostic."""

    category: str
    subcategory: str | None
    evidence: Mapping[str, Any]
    confidence: float


Rule = Callable[[Problem, Workspace, FixContext], FixProposal | None]


def _bare(name: str) -> str:
    return name.strip().strip('"').split(".")[-1].strip('"')


def _changes(workspace: Workspace, edited: dict[str, str]) -> tuple[FileChange, ...]:
    return tuple(
        FileChange(path, workspace.read(path), after)
        for path, after in sorted(edited.items())
        if after != workspace.read(path)
    )


def _form_of(changes: tuple[FileChange, ...]) -> FixForm:
    only_mapping = all(change.path.endswith(MAPPING_SUFFIXES) for change in changes)
    return FixForm.MAPPING if only_mapping else FixForm.CODE


def _replace_literal(text: str, old: str, new: str) -> str:
    return re.sub(rf"(?P<q>['\"]){re.escape(old)}(?P=q)", lambda m: f"{m['q']}{new}{m['q']}", text)


# 1. Renommage de colonne -----------------------------------------------------------------


def _renamed_column(problem: Problem, context: FixContext) -> tuple[str, str, float] | None:
    old = problem.evidence.get("column") or problem.evidence.get("column2")
    if not old:
        return None
    old = _bare(str(old))
    if suggestion := problem.evidence.get("suggestion"):
        return old, _bare(str(suggestion)), 0.95
    if context.observed_columns:
        close = difflib.get_close_matches(old, context.observed_columns, n=2, cutoff=0.6)
        if len(close) == 1:
            return old, close[0], 0.75
    return None


def rename_column(
    problem: Problem, workspace: Workspace, context: FixContext
) -> FixProposal | None:
    if (problem.category, problem.subcategory) not in {
        ("schema", "column_renamed"),
        ("schema", "column_missing"),
    }:
        return None
    if (renamed := _renamed_column(problem, context)) is None:
        return None
    old, new, certainty = renamed
    if old.lower() == new.lower():
        return None

    edited: dict[str, str] = {}
    for path in workspace.paths(".sql"):
        text = workspace.read(path)
        trees = sql.parse(text, context.dialect)
        if trees and (edits := sql.rename_edits(text, trees, old, new)):
            edited[path] = sql.apply(text, edits)
    for path in workspace.paths(*CODE_SUFFIXES):
        edited[path] = _replace_literal(workspace.read(path), old, new)
    yaml_name = re.compile(
        rf"^(?P<head>\s*-?\s*name:\s*)(?P<q>['\"]?){re.escape(old)}(?P=q)\s*$", re.M
    )
    for path in workspace.paths(*MAPPING_SUFFIXES):
        edited[path] = yaml_name.sub(
            lambda m: f"{m['head']}{m['q']}{new}{m['q']}", workspace.read(path)
        )

    changes = _changes(workspace, edited)
    if not changes:
        return None
    notes = [
        "Les colonnes de sortie gardent leur nom (alias) : les modèles en aval ne changent pas."
    ]
    if any(c.path.endswith(CODE_SUFFIXES) for c in changes):
        notes.append(
            "Dans le code Python, le nom est remplacé tel quel : vérifier les écritures en aval."
        )
    return FixProposal(
        rule_id="fix.rename_column",
        form=_form_of(changes),
        summary=f"Remplacer la colonne {old} par {new}, renommée dans la source.",
        changes=changes,
        confidence=round(problem.confidence * certainty, 3),
        notes=tuple(notes),
        parameters={"old": old, "new": new},
    )


# 2. Conversion de format de date ----------------------------------------------------------

DATE_FORMATS = (
    "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d", "%Y%m%d", "%d/%m/%y",
    "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M",
)  # fmt: skip
_TO_POSTGRES = {
    "%Y": "YYYY",
    "%y": "YY",
    "%m": "MM",
    "%d": "DD",
    "%H": "HH24",
    "%M": "MI",
    "%S": "SS",
}
_SQL_DATE_FORMAT = re.compile(r"to_(?:date|timestamp)\s*\([^,()]+,\s*'(?P<fmt>[^']+)'\s*\)", re.I)


def infer_date_formats(value: str) -> list[str]:
    """Formats qui lisent cette valeur. Plusieurs résultats : valeur ambiguë (01/02/2026)."""
    matches = []
    for fmt in DATE_FORMATS:
        try:
            datetime.strptime(value.strip(), fmt)
        except ValueError:
            continue
        matches.append(fmt)
    return matches


def to_postgres_format(fmt: str) -> str:
    return re.sub(r"%[YymdHMS]", lambda m: _TO_POSTGRES[m[0]], fmt).replace("T", '"T"')


def _date_literals(text: str) -> set[str]:
    return {m[2] for m in re.finditer(r"(['\"])(%[^'\"]*%[^'\"]*)\1", text) if m[2] in DATE_FORMATS}


def convert_date_format(
    problem: Problem, workspace: Workspace, context: FixContext
) -> FixProposal | None:
    if (problem.category, problem.subcategory) != ("format", "date_format"):
        return None
    value = problem.evidence.get("value")
    candidates = infer_date_formats(str(value)) if value else []
    if not candidates:
        return None
    chosen, ambiguous = candidates[0], len(candidates) > 1

    edited: dict[str, str] = {}
    expected = problem.evidence.get("expected")
    python_literals = (
        {str(expected)}
        if expected
        else set().union(
            *(_date_literals(workspace.read(p)) for p in workspace.paths(*CODE_SUFFIXES))
        )
    )
    if len(python_literals) == 1 and chosen not in python_literals:
        [current] = python_literals
        for path in workspace.paths(*CODE_SUFFIXES):
            edited[path] = _replace_literal(workspace.read(path), current, chosen)

    sql_formats = {
        m["fmt"]
        for p in workspace.paths(".sql")
        for m in _SQL_DATE_FORMAT.finditer(workspace.read(p))
    }
    target = to_postgres_format(chosen)
    if len(sql_formats) == 1 and target not in sql_formats:
        [current] = sql_formats
        for path in workspace.paths(".sql"):
            edited[path] = workspace.read(path).replace(f"'{current}'", f"'{target}'")

    changes = _changes(workspace, edited)
    if not changes:
        return None
    notes = [f"Format déduit de la valeur reçue « {value} »."]
    if ambiguous:
        notes.append(
            f"Valeur ambiguë : elle se lit aussi avec {', '.join(candidates[1:])}. "
            "Le test en sandbox sur l'échantillon tranchera."
        )
    return FixProposal(
        rule_id="fix.convert_date_format",
        form=FixForm.CODE,
        summary=f"Lire les dates au format {chosen}, désormais utilisé par la source.",
        changes=changes,
        confidence=round(problem.confidence * (0.5 if ambiguous else 0.9), 3),
        notes=tuple(notes),
        parameters={"format": chosen, "postgres_format": target, "ambiguous": ambiguous},
    )


# 3. Cast de type --------------------------------------------------------------------------


def cast_column_type(
    problem: Problem, workspace: Workspace, context: FixContext
) -> FixProposal | None:
    if (problem.category, problem.subcategory) != ("schema", "type_changed"):
        return None
    column, expected = problem.evidence.get("column"), problem.evidence.get("expected")
    if (
        not column
        or not expected
        or not re.fullmatch(r"[A-Za-z][\w ]*(?:\(\d+(?:,\s*\d+)?\))?", str(expected))
    ):
        return None
    column = _bare(str(column))

    target = workspace.find_model(problem.evidence.get("dataset") or problem.evidence.get("table"))
    paths = [target] if target else list(workspace.paths(".sql"))
    edited: dict[str, str] = {}
    for path in paths:
        text = workspace.read(path)
        trees = sql.parse(text, context.dialect) or []
        edits = []
        for projection in sql.projection_named(trees, column):
            inner = projection.this if projection.args.get("alias") else projection
            if not isinstance(inner, exp.Column) or (span := sql.column_span(inner)) is None:
                continue
            original = text[span[0] : span[1]]
            replacement = f"cast({original} as {expected})"
            if inner is projection:
                replacement += f" as {_bare(original)}"
            edits.append(sql.Edit(span[0], span[1], replacement))
        if edits:
            edited[path] = sql.apply(text, edits)
    if not edited or len(edited) > 3:
        return None
    changes = _changes(workspace, edited)
    return FixProposal(
        rule_id="fix.cast_column_type",
        form=FixForm.CODE,
        summary=f"Convertir explicitement la colonne {column} en {expected}.",
        changes=changes,
        confidence=round(problem.confidence * 0.85, 3),
        notes=("Le cast échoue sur une valeur non convertible : le test en sandbox le vérifie.",),
        parameters={"column": column, "type": str(expected)},
    )


# 4. Dédoublonnage -------------------------------------------------------------------------


def _duplicated_model(problem: Problem, workspace: Workspace) -> str | None:
    if model := workspace.find_model(problem.evidence.get("dataset")):
        return model
    constraint = str(problem.evidence.get("constraint") or "")
    table = re.sub(r"_(?:pkey|key|unique|uniq|idx)$", "", constraint)
    return workspace.find_model(table) if table else None


def deduplicate(problem: Problem, workspace: Workspace, context: FixContext) -> FixProposal | None:
    if problem.category != "duplicates":
        return None
    path = _duplicated_model(problem, workspace)
    if path is None or (edit := sql.distinct_edit(workspace.read(path), context.dialect)) is None:
        return None
    changes = _changes(workspace, {path: sql.apply(workspace.read(path), [edit])})
    return FixProposal(
        rule_id="fix.deduplicate",
        form=FixForm.CODE,
        summary=f"Éliminer les lignes en double dans {PurePosixPath(path).stem}.",
        changes=changes,
        confidence=round(problem.confidence * 0.6, 3),
        notes=(
            "DISTINCT retire les lignes strictement identiques. Si les doublons diffèrent sur "
            "d'autres colonnes, l'erreur persiste et le test en sandbox échoue.",
        ),
        parameters={"model": path},
    )


# 5. Mise en quarantaine des valeurs nulles -----------------------------------------------


def quarantine_nulls(
    problem: Problem, workspace: Workspace, context: FixContext
) -> FixProposal | None:
    if (problem.category, problem.subcategory) != ("values", "null") or not workspace.is_dbt:
        return None
    column = problem.evidence.get("column")
    if not column or not re.fullmatch(r"[A-Za-z_]\w*", _bare(str(column))):
        return None
    column = _bare(str(column))
    path = workspace.find_model(problem.evidence.get("dataset") or problem.evidence.get("table"))
    if path is None:
        return None

    text = workspace.read(path)
    keep = sql.filter_edits(text, context.dialect, f"{column} is not null")
    reject = sql.filter_edits(text, context.dialect, f"{column} is null")
    if keep is None or reject is None:
        return None
    model = PurePosixPath(path)
    quarantine_path = str(model.with_name(f"{model.stem}__quarantine.sql"))
    if quarantine_path in workspace:
        return None
    header = (
        f"-- Lignes de {model.stem} écartées par le pipeline auto-réparateur : "
        f"{column} est nul.\n-- À examiner puis corriger à la source.\n"
    )
    changes = (
        FileChange(path, text, sql.apply(text, keep)),
        FileChange(quarantine_path, None, header + sql.apply(text, reject)),
    )
    return FixProposal(
        rule_id="fix.quarantine_nulls",
        form=FixForm.QUARANTINE,
        summary=f"Mettre en quarantaine les lignes de {model.stem} dont {column} est nul.",
        changes=changes,
        confidence=round(problem.confidence * 0.8, 3),
        notes=("Aucune ligne perdue : les lignes écartées restent dans le modèle de quarantaine.",),
        parameters={"column": column, "model": path, "quarantine_model": quarantine_path},
    )


CATALOGUE: tuple[Rule, ...] = (
    rename_column,
    convert_date_format,
    cast_column_type,
    deduplicate,
    quarantine_nulls,
)


def propose(
    problem: Problem, workspace: Workspace, context: FixContext | None = None
) -> FixProposal | None:
    """Premier correctif du catalogue applicable à ce problème, ou None."""
    context = context or FixContext()
    for rule in CATALOGUE:
        if (proposal := rule(problem, workspace, context)) is not None:
            return proposal
    return None
