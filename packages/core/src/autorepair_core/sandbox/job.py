"""Préparation d'un travail de sandbox : modèles rendus et traduits pour DuckDB, échantillon.

Tout ce qui demande l'analyse SQL se fait ici, hors sandbox : la sandbox n'exécute qu'un
script autonome sur du SQL DuckDB déjà prêt.
"""

import base64
import re
from typing import Any

import sqlglot
from pydantic import BaseModel, Field
from sqlglot.errors import SqlglotError

from autorepair_core.fixes import encoding as file_encoding
from autorepair_core.fixes.models import FixForm

# Limites par exécution (chapitre 9).
MAX_SAMPLE_ROWS = 100_000
MAX_SAMPLE_TABLES = 20
MAX_DURATION_SECONDS = 600
MAX_SAMPLE_FILES = 5
MAX_FILE_BYTES = 1_048_576

_IDENTIFIER = re.compile(r"^[A-Za-z_][\w$]{0,127}$")
_CONFIG = re.compile(r"\{\{\s*config\s*\(.*?\)\s*\}\}", re.DOTALL)
_REF = re.compile(
    r"\{\{\s*ref\s*\(\s*['\"](?:[\w.-]+['\"]\s*,\s*['\"])?(?P<name>[\w.-]+)['\"]\s*\)\s*\}\}"
)
_SOURCE = re.compile(
    r"\{\{\s*source\s*\(\s*['\"][\w.-]+['\"]\s*,\s*['\"](?P<name>[\w.-]+)['\"]\s*\)\s*\}\}"
)
_COMMENT = re.compile(r"\{#.*?#\}", re.DOTALL)
_ANY_JINJA = re.compile(r"\{\{|\{%")


class UnsupportedJobError(Exception):
    """Le correctif ne peut pas être exécuté en sandbox (Python, macro Jinja, SQL illisible)."""


class SampleTable(BaseModel):
    columns: list[str] = Field(min_length=1, max_length=500)
    rows: list[list[Any]] = Field(max_length=MAX_SAMPLE_ROWS)


def render_dbt(sql: str) -> str:
    """Rendu minimal d'un modèle dbt : `ref`, `source` et `config`. Le reste est refusé."""
    rendered = _COMMENT.sub("", _CONFIG.sub("", sql))
    rendered = _SOURCE.sub(lambda m: m["name"], _REF.sub(lambda m: m["name"], rendered))
    if _ANY_JINJA.search(rendered):
        raise UnsupportedJobError("macro ou bloc Jinja non pris en charge par la sandbox")
    return rendered


def to_duckdb(sql: str, dialect: str) -> str:
    try:
        statements = [
            s for s in sqlglot.transpile(render_dbt(sql), read=dialect, write="duckdb") if s.strip()
        ]
    except SqlglotError as exc:
        raise UnsupportedJobError(f"SQL non traduisible pour DuckDB : {exc}") from exc
    if len(statements) != 1:
        raise UnsupportedJobError("le modèle doit contenir une seule requête")
    return statements[0]


def check_sample(tables: dict[str, SampleTable]) -> None:
    if not tables:
        raise UnsupportedJobError("aucun échantillon de données pour ce run")
    if len(tables) > MAX_SAMPLE_TABLES:
        raise UnsupportedJobError("trop de tables dans l'échantillon")
    if sum(len(t.rows) for t in tables.values()) > MAX_SAMPLE_ROWS:
        raise UnsupportedJobError(f"échantillon limité à {MAX_SAMPLE_ROWS} lignes")
    for name, table in tables.items():
        if not _IDENTIFIER.match(name) or not all(_IDENTIFIER.match(c) for c in table.columns):
            raise UnsupportedJobError(f"nom de table ou de colonne invalide : {name}")
        if any(len(row) != len(table.columns) for row in table.rows):
            raise UnsupportedJobError(f"lignes de longueur incohérente dans {name}")


def build_decode_job(
    changes: list[dict[str, Any]], parameters: dict[str, Any], files: dict[str, bytes]
) -> dict[str, Any]:
    """Travail de lecture : les fichiers reçus, décodés avec l'encodage d'origine puis corrigé.

    Le correctif ne doit changer que l'encodage déclaré : la preuve porte alors sur tout le
    correctif, sans exécuter le code du client."""
    target = str(parameters.get("encoding") or "")
    if not files:
        raise UnsupportedJobError("aucun échantillon de fichier pour ce run")
    if len(files) > MAX_SAMPLE_FILES or any(len(c) > MAX_FILE_BYTES for c in files.values()):
        raise UnsupportedJobError("échantillon de fichiers trop volumineux")
    for change in changes:
        before = change.get("before")
        if before is None or not file_encoding.only_encoding_changed(
            before, change["after"], target
        ):
            raise UnsupportedJobError("le correctif change autre chose que l'encodage déclaré")
    return {
        "kind": "decode",
        "files": {name: base64.b64encode(data).decode() for name, data in files.items()},
        "source_encoding": str(parameters.get("source_encoding") or "utf-8"),
        "encoding": target,
    }


def build_job(
    *,
    form: FixForm,
    changes: list[dict[str, Any]],
    parameters: dict[str, Any],
    tables: dict[str, SampleTable],
    healthy_tables: dict[str, SampleTable] | None = None,
    dialect: str = "postgres",
    assertions: list[dict[str, str]] | None = None,
    files: dict[str, bytes] | None = None,
) -> dict[str, Any]:
    if form is FixForm.CODE and parameters.get("encoding"):
        return build_decode_job(changes, parameters, files or {})
    check_sample(tables)
    if healthy_tables:
        check_sample(healthy_tables)
    if any(
        not change["path"].endswith(".sql")
        for change in changes
        if not change["path"].endswith((".yml", ".yaml"))
    ):
        raise UnsupportedJobError(
            "les correctifs de code Python ne sont pas encore exécutés en sandbox"
        )

    models = []
    for change in changes:
        if not change["path"].endswith(".sql"):
            continue
        is_quarantine = form is FixForm.QUARANTINE and change["path"] == parameters.get(
            "quarantine_model"
        )
        models.append(
            {
                "path": change["path"],
                "role": "quarantine" if is_quarantine else "target",
                "before": None
                if change.get("before") is None
                else to_duckdb(change["before"], dialect),
                "after": to_duckdb(change["after"], dialect),
            }
        )
    targets = [m for m in models if m["role"] == "target"]
    if len(targets) != 1:
        raise UnsupportedJobError("la sandbox teste un modèle corrigé à la fois")

    return {
        "tables": {name: t.model_dump() for name, t in tables.items()},
        "healthy_tables": None
        if not healthy_tables
        else {n: t.model_dump() for n, t in healthy_tables.items()},
        "models": models,
        "assertions": assertions or [],
    }


def assertions_for(
    category: str | None,
    subcategory: str | None,
    evidence: dict[str, Any],
    parameters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Contrôles propres à la panne : la sortie corrigée ne doit plus la contenir."""
    parameters = parameters or {}
    if (category, subcategory) == ("values", "outlier") and parameters.get("bounds"):
        return [{"type": "within_bounds", "column": parameters["column"], **parameters["bounds"]}]
    if (category, subcategory) == ("values", "null") and evidence.get("column"):
        return [{"type": "not_null", "column": str(evidence["column"]).split(".")[-1]}]
    if category == "duplicates":
        if evidence.get("key_columns"):
            # La contrainte porte sur une clé : des lignes distinctes de même clé restent fautives.
            return [{"type": "unique_key", "columns": str(evidence["key_columns"])}]
        return [{"type": "no_duplicate_rows"}]
    return []
