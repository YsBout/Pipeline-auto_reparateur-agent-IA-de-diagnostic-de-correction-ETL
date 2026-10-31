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

from autorepair_core.fixes import encoding, sql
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


def _failing_model(problem: Problem, workspace: Workspace) -> str | None:
    """Fichier du modèle en panne, s'il est connu et unique."""
    return workspace.find_model(problem.evidence.get("dataset") or problem.evidence.get("table"))


def _sql_scope(problem: Problem, workspace: Workspace) -> list[str]:
    """Fichiers SQL à corriger : le seul modèle en panne quand il est connu. Ailleurs, les
    modèles en aval lisent la colonne de sortie (inchangée) et les scripts sont sans rapport."""
    model = _failing_model(problem, workspace)
    return [model] if model else list(workspace.paths(".sql"))


def _in_sources(text: str, pattern: re.Pattern[str], repl: Callable[[re.Match[str]], str]) -> str:
    """Remplacement limité aux déclarations `sources:` d'un YAML dbt : les colonnes des modèles
    (contrats) gardent le nom de sortie, conservé par l'alias."""
    lines, inside = [], False
    for line in text.splitlines(keepends=True):
        if re.match(r"[^\s#]", line):
            inside = line.startswith("sources:")
        lines.append(pattern.sub(repl, line) if inside else line)
    return "".join(lines)


def _input_column(path: str, workspace: Workspace, context: FixContext, column: str) -> str:
    """Colonne lue en entrée derrière une colonne de sortie (`user_id as customer_id`) : un
    WHERE ne voit que les colonnes d'entrée (PostgreSQL refuse l'alias)."""
    trees = sql.parse(workspace.read(path), context.dialect) or []
    for projection in sql.projection_named(trees, column):
        inner = projection.this if projection.args.get("alias") else projection
        if isinstance(inner, exp.Column):
            return inner.name
    return column


def _output_expression(
    path: str, workspace: Workspace, context: FixContext, column: str
) -> str | None:
    """Expression SQL qui produit la colonne de sortie dans le modèle, quand ce n'est pas une
    simple colonne lue ; None si elle contient du Jinja (masqué à l'analyse)."""
    trees = sql.parse(workspace.read(path), context.dialect) or []
    for projection in sql.projection_named(trees, column):
        inner = projection.this if projection.args.get("alias") else projection
        if not isinstance(inner, exp.Column):
            written = inner.sql(dialect=context.dialect)
            return None if "_j_" in written else written
    return None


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
    model = _failing_model(problem, workspace)
    for path in [model] if model else workspace.paths(".sql"):
        text = workspace.read(path)
        trees = sql.parse(text, context.dialect)
        if trees and (edits := sql.rename_edits(text, trees, old, new)):
            edited[path] = sql.apply(text, edits)
    if model is None:
        # Modèle inconnu (pipeline Python) : le nom est remplacé dans le code.
        for path in workspace.paths(*CODE_SUFFIXES):
            edited[path] = _replace_literal(workspace.read(path), old, new)
    yaml_name = re.compile(
        rf"^(?P<head>\s*-?\s*name:\s*)(?P<q>['\"]?){re.escape(old)}(?P=q)\s*$", re.M
    )

    def yaml_renamed(m: re.Match[str]) -> str:
        return f"{m['head']}{m['q']}{new}{m['q']}"

    for path in workspace.paths(*MAPPING_SUFFIXES):
        text = workspace.read(path)
        edited[path] = (
            _in_sources(text, yaml_name, yaml_renamed)
            if model
            else yaml_name.sub(yaml_renamed, text)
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
    if not value:
        return None
    candidates = _formats_for_all(str(value), context)
    if len(candidates) != 1:
        # Aucun format, ou plusieurs lectures possibles (01/02 : 1er février ou 2 janvier ?) :
        # deviner produirait des dates fausses qui passent les tests. On laisse décider un humain.
        return None
    [chosen] = candidates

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

    model = _failing_model(problem, workspace)
    columns = [c for c, values in context.observed_values.items() if str(value) in values]
    if not edited and model and len(columns) == 1:
        # Pas de format écrit dans le modèle (cast implicite) : lecture explicite au bon format.
        [column] = columns
        text = workspace.read(model)
        read = f"to_date({column}, '{target}')"
        rewritten = re.sub(
            rf"cast\(\s*{re.escape(column)}\s+as\s+date\s*\)", read, text, flags=re.I
        )
        rewritten = re.sub(rf"\b{re.escape(column)}::date\b", read, rewritten, flags=re.I)
        if rewritten != text:
            edited[model] = rewritten

    changes = _changes(workspace, edited)
    if not changes:
        return None
    return FixProposal(
        rule_id="fix.convert_date_format",
        form=FixForm.CODE,
        summary=f"Lire les dates au format {chosen}, désormais utilisé par la source.",
        changes=changes,
        confidence=round(problem.confidence * 0.9, 3),
        notes=(f"Seul format compatible avec la valeur « {value} » et l'échantillon observé.",),
        parameters={"format": chosen, "postgres_format": target},
    )


def _formats_for_all(value: str, context: FixContext) -> list[str]:
    """Formats qui lisent la valeur en erreur et toutes les valeurs de sa colonne."""
    candidates = infer_date_formats(value)
    for values in context.observed_values.values():
        if value not in values:
            continue
        for other in values:
            candidates = [fmt for fmt in candidates if fmt in infer_date_formats(other)]
    return candidates


# 2 bis. Conversion de format de nombre -------------------------------------------------

_CURRENCY = "€$£"
_THOUSANDS = re.compile(r"^-?\d{1,3}(?:,\d{3})+$")
_NUMBER_SHAPE = re.compile(r"^-?[\d \u00a0.,]+\s?[€$£]?$")


def number_normalization(values: list[str]) -> tuple[list[str], str | None] | None:
    """Caractères à retirer et séparateur décimal à convertir, valables pour toutes les valeurs.
    None si une valeur ne se lit pas sans ambiguïté."""
    if not values or not all(_NUMBER_SHAPE.match(v.strip()) for v in values):
        return None
    strip = [c for c in (" ", "\u00a0", *_CURRENCY) if any(c in v for v in values)]
    commas = any("," in v for v in values)
    dots = any("." in v for v in values)
    grouped = [v.strip() for v in values if "," in v]
    if commas and not dots and all(_THOUSANDS.match(v) for v in grouped):
        # « 1,000 » ou « 12,500,000 » : groupes de trois chiffres, la virgule sépare les
        # milliers (une virgule décimale donne d'ordinaire deux décimales, « 12,50 »).
        return [*strip, ","], None
    if commas and dots:
        # « 1.234,50 » : le point groupe les milliers, la virgule est décimale.
        if not all(v.rfind(",") > v.rfind(".") for v in values if "," in v and "." in v):
            return None
        strip.append(".")
    decimal = "," if commas else None
    for v in values:
        cleaned = v.strip()
        for c in strip:
            cleaned = cleaned.replace(c, "")
        if decimal:
            cleaned = cleaned.replace(decimal, ".")
        try:
            float(cleaned)
        except ValueError:
            return None
    return strip, decimal


def convert_number_format(
    problem: Problem, workspace: Workspace, context: FixContext
) -> FixProposal | None:
    if (problem.category, problem.subcategory) != ("format", "number_format"):
        return None
    value = str(problem.evidence.get("value") or "")
    columns = [c for c, values in context.observed_values.items() if value and value in values]
    if len(columns) != 1:
        return None
    [column] = columns
    normalization = number_normalization(list(context.observed_values[column]))
    if normalization is None:
        return None
    strip, decimal = normalization
    expression = "{col}"
    for c in strip:
        expression = f"replace({expression}, '{c}', '')"
    if decimal:
        expression = f"replace({expression}, '{decimal}', '.')"
    target_type = str(problem.evidence.get("type") or "numeric")
    if not re.fullmatch(r"[a-z ]+", target_type):
        return None
    template = f"cast({expression} as {target_type})"

    edited: dict[str, str] = {}
    for path in _sql_scope(problem, workspace):
        text = workspace.read(path)
        trees = sql.parse(text, context.dialect)
        if trees and (edits := sql.wrap_column_edits(text, trees, column, template)):
            edited[path] = sql.apply(text, edits)
    changes = _changes(workspace, edited)
    if not changes or len(changes) > 3:
        return None
    readable = ", ".join(repr(c) for c in strip) or "aucun"
    return FixProposal(
        rule_id="fix.convert_number_format",
        form=FixForm.CODE,
        summary=f"Convertir la colonne {column}, désormais écrite « {value} », en nombre.",
        changes=changes,
        confidence=round(problem.confidence * 0.8, 3),
        notes=(
            f"Caractères retirés : {readable} ; séparateur décimal : {decimal or '.'} ; "
            "règle vérifiée sur toutes les valeurs de l'échantillon.",
        ),
        parameters={"column": column, "strip": strip, "decimal": decimal, "type": target_type},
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


def _quarantine(
    problem: Problem,
    workspace: Workspace,
    context: FixContext,
    keep: str,
    reject: str,
    reason: str,
) -> tuple[str, str, tuple[FileChange, ...]] | None:
    """Modèle filtré par `keep` et modèle de quarantaine voisin qui reçoit les lignes `reject` :
    (modèle, modèle de quarantaine, modifications). None si le modèle est introuvable."""
    path = workspace.find_model(problem.evidence.get("dataset") or problem.evidence.get("table"))
    if path is None:
        return None
    text = workspace.read(path)
    kept = sql.filter_edits(text, context.dialect, keep)
    rejected = sql.filter_edits(text, context.dialect, reject)
    if kept is None or rejected is None:
        return None
    model = PurePosixPath(path)
    quarantine_path = str(model.with_name(f"{model.stem}__quarantine.sql"))
    if quarantine_path in workspace:
        return None
    header = (
        f"-- Lignes de {model.stem} écartées par le pipeline auto-réparateur : {reason}.\n"
        "-- À examiner puis corriger à la source.\n"
    )
    return (
        path,
        quarantine_path,
        (
            FileChange(path, text, sql.apply(text, kept)),
            FileChange(quarantine_path, None, header + sql.apply(text, rejected)),
        ),
    )


def quarantine_nulls(
    problem: Problem, workspace: Workspace, context: FixContext
) -> FixProposal | None:
    if (problem.category, problem.subcategory) != ("values", "null") or not workspace.is_dbt:
        return None
    column = problem.evidence.get("column")
    if not column or not re.fullmatch(r"[A-Za-z_]\w*", _bare(str(column))):
        return None
    column = _bare(str(column))
    model = _failing_model(problem, workspace)
    read = _input_column(model, workspace, context, column) if model else column
    built = _quarantine(
        problem,
        workspace,
        context,
        f"{read} is not null",
        f"{read} is null",
        f"{column} est nul",
    )
    if built is None:
        return None
    path, quarantine_path, changes = built
    return FixProposal(
        rule_id="fix.quarantine_nulls",
        form=FixForm.QUARANTINE,
        summary=f"Mettre en quarantaine les lignes de {PurePosixPath(path).stem} dont {column} "
        "est nul.",
        changes=changes,
        confidence=round(problem.confidence * 0.8, 3),
        notes=("Aucune ligne perdue : les lignes écartées restent dans le modèle de quarantaine.",),
        parameters={"column": column, "model": path, "quarantine_model": quarantine_path},
    )


# 5 bis. Mise en quarantaine des valeurs aberrantes --------------------------------------

INTEGER_BOUNDS = {
    "smallint": (-(2**15), 2**15 - 1),
    "integer": (-(2**31), 2**31 - 1),
    "bigint": (-(2**63), 2**63 - 1),
}


def outlier_bounds(evidence: Mapping[str, Any]) -> dict[str, Any] | None:
    """Limites du type cible lues dans l'erreur : `numeric(p, s)` ou entier. None si l'erreur
    ne les donne pas : sans limite certaine, rien ne permet de dire qu'une valeur est aberrante."""
    if str(evidence.get("exponent") or "").isdigit() and str(evidence.get("scale") or "").isdigit():
        exponent, scale = int(evidence["exponent"]), int(evidence["scale"])
        if exponent <= 38 and scale <= 38:
            return {"kind": "numeric", "exponent": exponent, "scale": scale}
    if (kind := evidence.get("type")) in INTEGER_BOUNDS:
        low, high = INTEGER_BOUNDS[kind]
        return {"kind": "integer", "type": kind, "low": low, "high": high}
    return None


def outside_bounds(bounds: Mapping[str, Any], value: float) -> bool:
    if bounds["kind"] == "numeric":
        return bool(abs(round(value, bounds["scale"])) >= 10 ** bounds["exponent"])
    return not bounds["low"] <= value <= bounds["high"]


def _within(column: str, bounds: Mapping[str, Any]) -> str:
    if bounds["kind"] == "numeric":
        return f"abs(round({column}, {bounds['scale']})) < {10 ** bounds['exponent']}"
    return f"{column} between {bounds['low']} and {bounds['high']}"


def quarantine_outliers(
    problem: Problem, workspace: Workspace, context: FixContext
) -> FixProposal | None:
    """Écarte les seules lignes que le type cible ne peut pas contenir. La limite vient de
    l'erreur et la colonne de l'échantillon : une seule colonne doit la dépasser."""
    if (problem.category, problem.subcategory) != ("values", "outlier") or not workspace.is_dbt:
        return None
    bounds = outlier_bounds(problem.evidence)
    if bounds is None:
        return None
    columns = [
        name
        for name, (low, high) in context.observed_ranges.items()
        if outside_bounds(bounds, low) or outside_bounds(bounds, high)
    ]
    if len(columns) != 1 or not re.fullmatch(r"[A-Za-z_]\w*", columns[0]):
        return None
    [column] = columns
    # La limite vaut pour la colonne écrite dans la table : son expression dans le modèle en
    # panne (`cast(amount as numeric) / 100 as amount`), sinon la colonne lue, convertie en
    # nombre si elle arrive en texte (zone d'atterrissage).
    model = _failing_model(problem, workspace)
    measured = (_output_expression(model, workspace, context, column) if model else None) or (
        f"cast({column} as numeric)" if column in context.observed_values else column
    )
    within = _within(measured, bounds)
    limit = (
        f"valeur absolue < 10^{bounds['exponent']} après arrondi à {bounds['scale']} décimale(s)"
        if bounds["kind"] == "numeric"
        else f"{bounds['type']}, de {bounds['low']} à {bounds['high']}"
    )
    built = _quarantine(
        problem,
        workspace,
        context,
        f"({column} is null or {within})",
        f"{column} is not null and not ({within})",
        f"{column} hors de la limite du type ({limit})",
    )
    if built is None:
        return None
    path, quarantine_path, changes = built
    return FixProposal(
        rule_id="fix.quarantine_outliers",
        form=FixForm.QUARANTINE,
        summary=f"Mettre en quarantaine les lignes de {PurePosixPath(path).stem} dont {column} "
        "dépasse les limites du type cible.",
        changes=changes,
        confidence=round(problem.confidence * 0.7, 3),
        notes=(
            "Seules les lignes que la table ne peut pas contenir sont écartées "
            f"(limite : {limit}).",
            "Aucune ligne perdue : elles restent dans le modèle de quarantaine. Une valeur "
            "aberrante relève souvent d'un changement d'unité à la source : à confirmer avec "
            "son producteur.",
        ),
        parameters={
            "column": column,
            "bounds": bounds,
            "model": path,
            "quarantine_model": quarantine_path,
        },
    )


# 6. Encodage du fichier source ------------------------------------------------------------

FRAME_REACH = 10  # lignes après celle de la trace où chercher l'encodage déclaré (appel multiligne)


def _frame_lines(problem: Problem, workspace: Workspace) -> dict[str, set[int]]:
    """Lignes du dépôt citées par la trace : `/opt/airflow/dags/load.py:31` -> `dags/load.py`."""
    lines: dict[str, set[int]] = {}
    for frame in str(problem.evidence.get("frames") or "").splitlines():
        location, _, line = frame.rpartition(":")
        if not line.isdigit():
            continue
        for path in workspace.paths(*CODE_SUFFIXES):
            if location == path or location.endswith("/" + path):
                lines.setdefault(path, set()).add(int(line))
    return lines


def declare_file_encoding(
    problem: Problem, workspace: Workspace, context: FixContext
) -> FixProposal | None:
    if (problem.category, problem.subcategory) != ("encoding", "invalid_bytes"):
        return None
    if not encoding.is_utf8(str(problem.evidence.get("encoding") or "")):
        return None
    detected = {encoding.detect_encoding(data) for data in context.files.values()}
    # Chaque fichier reçu doit désigner le même encodage, sans doute possible.
    if len(detected) != 1:
        return None
    [chosen] = detected
    if chosen is None:
        return None

    found = {
        path: encoding.literals(workspace.read(path))
        for path in workspace.paths(*CODE_SUFFIXES, ".sql")
    }
    frames = _frame_lines(problem, workspace)
    if frames:
        # L'appel qui a échoué : le premier encodage déclaré à sa ligne ou juste après.
        targets: dict[str, list[encoding.Span]] = {}
        for path, lines in frames.items():
            for line in sorted(lines):
                after = [s for s in found.get(path, []) if line <= s[2] <= line + FRAME_REACH]
                if after and after[0] not in targets.get(path, []):
                    targets.setdefault(path, []).append(after[0])
        candidates = [(path, span) for path, spans in targets.items() for span in spans]
    else:
        candidates = [(path, span) for path, spans in found.items() for span in spans]
    if len(candidates) != 1:
        # Aucun appel, ou plusieurs lectures possibles : on ne devine pas lequel corriger.
        return None
    [(path, span)] = candidates
    text = workspace.read(path)
    after_text = encoding.replace_literals(text, [span], chosen)
    if after_text is None:
        return None
    changes = _changes(workspace, {path: after_text})
    readable = {"cp1252": "Windows-1252 (Latin-1 étendu)", "utf-16": "UTF-16"}[chosen]
    return FixProposal(
        rule_id="fix.declare_file_encoding",
        form=FixForm.CODE,
        summary=f"Lire le fichier source en {readable} au lieu d'UTF-8.",
        changes=changes,
        confidence=round(problem.confidence * 0.85, 3),
        notes=(
            f"Encodage déduit des octets de {len(context.files)} fichier(s) reçu(s) : ils ne sont "
            "pas de l'UTF-8 valide et se lisent entièrement, sans caractère de contrôle, en "
            f"{readable}.",
            "Si la source revient à l'UTF-8, la lecture échouera de nouveau : à confirmer avec "
            "le producteur du fichier.",
        ),
        parameters={"encoding": chosen, "source_encoding": "utf-8", "path": path},
    )


CATALOGUE: tuple[Rule, ...] = (
    rename_column,
    convert_date_format,
    convert_number_format,
    cast_column_type,
    deduplicate,
    quarantine_nulls,
    quarantine_outliers,
    declare_file_encoding,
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
