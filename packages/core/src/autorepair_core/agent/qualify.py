"""Étape 2 — Qualifier : catégorie de panne et signature normalisée (F-11).

Catalogue de règles déterministes, essayé avant tout appel au LLM (chapitre 1). Chaque règle
reconnaît un message d'erreur de PostgreSQL, pandas, pandera, dbt, MySQL, BigQuery ou Snowflake
et en tire une explication en langage clair et ses éléments de preuve.
"""

import hashlib
import re
from dataclasses import dataclass, field
from enum import StrEnum

from autorepair_core.detection.extract import normalize_message


class Category(StrEnum):
    SCHEMA = "schema"
    FORMAT = "format"
    VALUES = "values"
    DUPLICATES = "duplicates"
    ENCODING = "encoding"
    CONSTRAINT = "constraint"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Rule:
    id: str
    category: Category
    subcategory: str
    pattern: re.Pattern[str]
    confidence: float
    cause: str
    error_types: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class Qualification:
    category: Category
    subcategory: str | None
    confidence: float
    cause: str
    evidence: dict[str, str]
    signature: str
    rule_id: str | None


def _rule(
    rule_id: str,
    category: Category,
    subcategory: str,
    pattern: str,
    confidence: float,
    cause: str,
    error_types: tuple[str, ...] = (),
) -> Rule:
    return Rule(
        rule_id,
        category,
        subcategory,
        re.compile(pattern, re.IGNORECASE),
        confidence,
        cause,
        frozenset(error_types),
    )


S, F, V, D, E, C = (
    Category.SCHEMA,
    Category.FORMAT,
    Category.VALUES,
    Category.DUPLICATES,
    Category.ENCODING,
    Category.CONSTRAINT,
)

# L'ordre compte : la première règle qui correspond l'emporte, des plus précises aux plus larges.
# Chaque explication n'utilise que des éléments toujours capturés par sa règle.
# fmt: off
RULES: tuple[Rule, ...] = (
    # Encodage
    _rule("encoding.invalid_bytes_sql", E, "invalid_bytes",
          r"invalid byte sequence for encoding \"(?P<encoding>[\w-]+)\"", 0.95,
          "Les données contiennent des octets invalides pour l'encodage {encoding} : la source "
          "a probablement changé d'encodage (par exemple Latin-1 au lieu d'UTF-8)."),
    _rule("encoding.invalid_bytes_python", E, "invalid_bytes",
          r"'(?P<encoding>[\w-]+)' codec can't (?:de|en)code", 0.95,
          "Les données contiennent des octets invalides pour l'encodage {encoding} : la source "
          "a probablement changé d'encodage (par exemple Latin-1 au lieu d'UTF-8)."),
    # Doublons
    _rule("duplicates.unique_violation", D, "unique_violation",
          r"duplicate key value violates unique constraint \"(?P<constraint>[^\"]+)\"", 0.95,
          "Des lignes en double violent la contrainte d'unicité {constraint}."),
    _rule("duplicates.unique_violation_mysql", D, "unique_violation",
          r"Duplicate entry '(?P<value>[^']*)' for key '(?P<constraint>[^']+)'", 0.95,
          "La valeur « {value} » apparaît en double et viole la contrainte d'unicité "
          "{constraint}."),
    _rule("duplicates.generic", D, "duplicate_rows",
          r"duplicate (?:rows|values|records)|contains duplicate|non-unique|not unique", 0.8,
          "Le jeu de données contient des doublons là où des valeurs uniques sont attendues."),
    # Format de date
    _rule("format.date_pattern", F, "date_format",
          r"time data '(?P<value>[^']*)' does not match format '(?P<expected>[^']*)'", 0.95,
          "La date « {value} » ne respecte pas le format attendu « {expected} » : la source a "
          "probablement changé son format de date."),
    _rule("format.date_sql", F, "date_format",
          r"invalid input syntax for type (?P<type>date|timestamp[\w ]*|time): "
          r"\"(?P<value>[^\"]*)\"", 0.95,
          "La valeur « {value} » n'est pas valide pour le type {type} : le format de date de la "
          "source a probablement changé."),
    _rule("format.date_out_of_range", F, "date_format",
          r"date/time field value out of range: \"(?P<value>[^\"]*)\"", 0.9,
          "La date « {value} » est hors limites : jour et mois probablement inversés dans la "
          "source."),
    _rule("format.date_unknown", F, "date_format",
          r"Unknown (?:datetime )?string format", 0.85,
          "Une date n'a pas pu être interprétée : format de date inattendu dans la source."),
    # Format de nombre
    _rule("format.number_float", F, "number_format",
          r"could not convert string to float: '(?P<value>[^']*)'", 0.9,
          "La valeur « {value} » n'est pas un nombre valide : séparateur décimal, espace ou "
          "unité probablement ajoutés par la source."),
    _rule("format.number_int", F, "number_format",
          r"invalid literal for int\(\) with base 10: '(?P<value>[^']*)'", 0.9,
          "La valeur « {value} » n'est pas un entier valide : séparateur, espace ou unité "
          "probablement ajoutés par la source."),
    _rule("format.number_sql", F, "number_format",
          r"invalid input syntax for type (?P<type>integer|bigint|smallint|numeric|"
          r"double precision|real): \"(?P<value>[^\"]*)\"", 0.95,
          "La valeur « {value} » n'est pas valide pour le type numérique {type}."),
    # Valeurs nulles ou aberrantes
    _rule("values.not_null_sql", V, "null",
          r"null value in column \"(?P<column>[^\"]+)\"(?: of relation \"(?P<table>[^\"]+)\")? "
          r"violates not-null constraint", 0.95,
          "La colonne {column} reçoit des valeurs nulles alors qu'elle n'en accepte pas."),
    _rule("values.not_null_pandera", V, "null",
          r"non-nullable series '(?P<column>[^']+)' contains null", 0.95,
          "La colonne {column} reçoit des valeurs nulles alors qu'elle n'en accepte pas."),
    _rule("values.nan_to_int", V, "null",
          r"Cannot convert non-finite values \(NA or inf\) to integer|"
          r"cannot convert float NaN to integer|Integer column has NA values", 0.9,
          "Des valeurs manquantes (NaN) empêchent la conversion d'une colonne en entier."),
    _rule("values.out_of_range", V, "outlier",
          r"numeric field overflow|value too long for type|out of range for type|"
          r"value out of range", 0.85,
          "Une valeur dépasse les limites de son type : valeur aberrante ou changement d'unité "
          "dans la source."),
    _rule("values.pandera_check", V, "outlier",
          r"Column '(?P<column>[^']+)' failed (?:element-wise validator|validator)[^<]*"
          r"<Check (?P<check>\w+)", 0.85,
          "Des valeurs de la colonne {column} ne passent pas le contrôle {check}."),
    # Contraintes
    _rule("constraint.foreign_key", C, "foreign_key",
          r"violates foreign key constraint \"(?P<constraint>[^\"]+)\"", 0.95,
          "Des lignes référencent des clés absentes de la table liée (contrainte "
          "{constraint})."),
    _rule("constraint.check", C, "check",
          r"violates check constraint \"(?P<constraint>[^\"]+)\"", 0.95,
          "Des lignes ne respectent pas la règle de la contrainte {constraint}."),
    # Schéma
    _rule("schema.type_mismatch", S, "type_changed",
          r"column \"(?P<column>[^\"]+)\" is of type (?P<expected>[\w ]+?) but expression is "
          r"of type (?P<actual>[\w ]+)", 0.85,
          "Le type de la colonne {column} a changé : attendu {expected}, reçu {actual}."),
    _rule("schema.type_cast", S, "type_changed",
          r"column \"(?P<column>[^\"]+)\" cannot be cast automatically to type "
          r"(?P<expected>[\w ]+)", 0.85,
          "Le type de la colonne {column} ne correspond plus au type attendu {expected}."),
    _rule("schema.column_missing_sql", S, "column_missing",
          r"column \"?(?P<column>[\w.]+)\"?(?: of relation \"(?P<table>[^\"]+)\")? "
          r"does not exist", 0.9,
          "La colonne {column} n'existe plus dans la source : elle a été supprimée ou renommée."),
    _rule("schema.column_missing_sqlite", S, "column_missing",
          r"no such column: (?P<column>[\w.]+)", 0.9,
          "La colonne {column} n'existe plus dans la source : elle a été supprimée ou renommée."),
    _rule("schema.column_missing_bigquery", S, "column_missing",
          r"Unrecognized name: (?P<column>\w+)", 0.9,
          "La colonne {column} n'existe plus dans la source : elle a été supprimée ou renommée."),
    _rule("schema.column_missing_snowflake", S, "column_missing",
          r"invalid identifier '\"?(?P<column>[\w.]+)", 0.9,
          "La colonne {column} n'existe plus dans la source : elle a été supprimée ou renommée."),
    _rule("schema.column_missing_pandas", S, "column_missing",
          r"^'(?P<column>[A-Za-z_][\w .-]*)'$|column '(?P<column2>[^']+)' not in dataframe", 0.8,
          "La colonne {column}{column2} est absente des données reçues : elle a été supprimée "
          "ou renommée dans la source.",
          error_types=("KeyError", "SchemaError", "pandera.errors.SchemaError")),
    _rule("schema.columns_not_in_index", S, "column_missing",
          r"\[(?P<column>[^\]]+)\] not in index", 0.8,
          "Les colonnes {column} sont absentes des données reçues : supprimées ou renommées "
          "dans la source."),
    _rule("schema.column_added", S, "column_added",
          r"INSERT has more expressions than target columns|has \d+ columns? but \d+|"
          r"column count (?:mismatch|doesn't match)|unexpected column|extra columns?", 0.8,
          "La source fournit un nombre de colonnes différent de celui attendu : une colonne a "
          "probablement été ajoutée."),
    _rule("schema.table_missing", S, "table_missing",
          r"relation \"(?P<table>[^\"]+)\" does not exist|Table '(?P<table2>[^']+)' doesn't exist",
          0.7,
          "La table {table}{table2} est introuvable : renommée, supprimée ou déplacée."),
)
# fmt: on

_RENAME_HINT = re.compile(r"Perhaps you meant to reference the column \"(?P<suggestion>[^\"]+)\"")
# PostgreSQL : « DETAIL:  Key (order_id, line)=(42, 1) already exists. »
_DUPLICATE_KEY = re.compile(r"Key \((?P<columns>[^)]+)\)=\(.*\) already exists")
_FRAME = re.compile(r'File "(?P<path>[^"]+)", line (?P<line>\d+)')
# Bornes du type cible, pour écarter les seules lignes impossibles à charger (F-14).
_NUMERIC_BOUND = re.compile(
    r"precision (?P<precision>\d+), scale (?P<scale>\d+) must round to an absolute value "
    r"less than 10\^(?P<exponent>\d+)"
)
_INTEGER_BOUND = re.compile(
    r"value \"(?P<value>-?\d+)\" is out of range for type (?P<type>smallint|integer|bigint)"
)
MAX_FRAMES = 20

UNKNOWN_CAUSE = (
    "Cause non reconnue par les règles déterministes ; une analyse par le modèle est nécessaire."
)


class _Evidence(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return ""


def signature_for(category: Category, subcategory: str | None, message: str) -> str:
    material = f"{category}/{subcategory or ''}:{normalize_message(message)}"
    return hashlib.sha256(material.encode()).hexdigest()[:32]


def qualify(
    *,
    error_type: str | None,
    message: str,
    traceback: str | None = None,
    logs: str | None = None,
    dataset: str | None = None,
) -> Qualification:
    for rule in RULES:
        if rule.error_types and (error_type or "") not in rule.error_types:
            continue
        match = rule.pattern.search(message)
        if match is None:
            continue

        evidence = _Evidence({k: v for k, v in match.groupdict().items() if v})
        if dataset:
            evidence.setdefault("dataset", dataset)
        subcategory, confidence, cause = rule.subcategory, rule.confidence, rule.cause

        if subcategory == "column_missing":
            # PostgreSQL et dbt suggèrent parfois la colonne voisine : c'est un renommage.
            hint = _RENAME_HINT.search("\n".join(filter(None, [message, traceback, logs])))
            if hint:
                evidence["suggestion"] = hint["suggestion"]
                subcategory, confidence = "column_renamed", 0.9
                cause = (
                    "La colonne {column}{column2} a probablement été renommée en {suggestion} "
                    "dans la source."
                )

        if rule.category is Category.DUPLICATES:
            key = _DUPLICATE_KEY.search("\n".join(filter(None, [message, traceback, logs])))
            if key:
                evidence["key_columns"] = ",".join(
                    c.strip().strip('"') for c in key["columns"].split(",")
                )

        if subcategory == "outlier":
            text = "\n".join(filter(None, [message, traceback, logs]))
            bound = _NUMERIC_BOUND.search(text) or _INTEGER_BOUND.search(text)
            if bound:
                evidence.update({k: v for k, v in bound.groupdict().items() if v})

        if rule.category is Category.ENCODING and traceback:
            # Où le fichier est lu : le correctif d'encodage vise cet appel précis.
            frames = [f"{m['path']}:{m['line']}" for m in _FRAME.finditer(traceback)]
            if frames:
                evidence["frames"] = "\n".join(frames[-MAX_FRAMES:])

        return Qualification(
            category=rule.category,
            subcategory=subcategory,
            confidence=confidence,
            cause=" ".join(cause.format_map(evidence).split()),
            evidence=dict(evidence),
            signature=signature_for(rule.category, subcategory, message),
            rule_id=rule.id,
        )

    return Qualification(
        category=Category.UNKNOWN,
        subcategory=None,
        confidence=0.0,
        cause=UNKNOWN_CAUSE,
        evidence={"dataset": dataset} if dataset else {},
        signature=signature_for(Category.UNKNOWN, None, f"{error_type or ''}:{message}"),
        rule_id=None,
    )
