# ruff: noqa: E501 (messages d'erreur réels, gardés sur une ligne)
"""Génération déterministe des pannes : un pipeline dbt synthétique, une panne injectée dans
ses données ou son schéma, l'erreur telle que PostgreSQL et dbt la rapportent, et la sortie
attendue d'une réparation correcte."""

import hashlib
import random
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from autorepair_core.sandbox.job import SampleTable

MODEL_PATH = "models/marts/fct_orders.sql"
MODEL = """\
{{ config(materialized='table') }}

select
    order_id,
    customer_email,
    to_date(order_date, 'YYYY-MM-DD') as order_date,
    amount_eur
from {{ ref('stg_orders') }}
where amount_eur > 0
"""
COLUMNS = ["order_id", "customer_email", "order_date", "amount_eur"]
CATEGORIES = ("schema", "date_format", "number_format", "values", "duplicates", "encoding")
PER_CATEGORY = 20
SECRET_SHARE = 0.2

AIRFLOW_NOISE = """\
[2026-10-23, 06:00:01 UTC] {{taskinstance.py:1234}} INFO - Executing <Task(DbtRunOperator): run_marts>
[2026-10-23, 06:00:04 UTC] {{subprocess.py:93}} INFO - 06:00:04  Running with dbt=1.9.0
[2026-10-23, 06:00:09 UTC] {{subprocess.py:93}} INFO - 06:00:09  1 of 1 START sql table model analytics.fct_orders
{body}
[2026-10-23, 06:00:10 UTC] {{taskinstance.py:2890}} ERROR - Task failed with exception
"""


@dataclass
class Scenario:
    id: str
    category: str
    level: int
    expected: tuple[str, str | None]
    logs: str
    tables: dict[str, SampleTable]
    # Lignes attendues du modèle (dans l'ordre des colonnes de sortie) après une réparation
    # correcte ; None si la panne n'admet pas de correction automatique sûre.
    expected_rows: list[list[Any]] | None
    files: dict[str, str] = field(
        default_factory=lambda: {"dbt_project.yml": "name: shop\n", MODEL_PATH: MODEL}
    )
    # Fichiers bruts lus par le run (nom -> octets), comme le webhook les transmet.
    raw_files: dict[str, bytes] = field(default_factory=dict)
    secret: bool = False


def _clean_rows(rng: random.Random, count: int = 30) -> list[list[Any]]:
    start = date(2026, 1, 1)
    return [
        [
            i,
            f"client{i}@exemple.fr",
            (start + timedelta(days=rng.randrange(0, 300))).isoformat(),
            round(rng.uniform(5, 500), 2),
        ]
        for i in range(1, count + 1)
    ]


def _expected(rows: list[list[Any]]) -> list[list[Any]]:
    """Sortie du modèle sain : montants positifs, dates converties."""
    return [[r[0], r[1], r[2], r[3]] for r in rows if r[3] is not None and r[3] > 0]


def _dbt_error(lines: list[str], level: int) -> str:
    body = "\n".join(
        ["06:00:10  Database Error in model fct_orders (models/marts/fct_orders.sql)", *lines]
    )
    if level < 3:
        return body
    noisy = "\n".join(
        f"[2026-10-23, 06:00:10 UTC] {{subprocess.py:93}} INFO - {line}"
        for line in body.splitlines()
    )
    return AIRFLOW_NOISE.replace("{body}", noisy)


def _table(columns: list[str], rows: list[list[Any]]) -> dict[str, SampleTable]:
    return {"stg_orders": SampleTable(columns=columns, rows=rows)}


# Schéma ---------------------------------------------------------------------------------

_RENAMES = {
    1: [("amount_eur", "amount"), ("customer_email", "email"), ("order_date", "ordered_on")],
    2: [
        ("amount_eur", "amount_euro"),
        ("customer_email", "customer_mail"),
        ("order_date", "order_dt"),
    ],
    3: [("amount_eur", "montant_ttc"), ("customer_email", "contact"), ("order_date", "jour")],
}


def schema(rng: random.Random, index: int, level: int) -> Scenario:
    old, new = rng.choice(_RENAMES[level])
    rows = _clean_rows(rng)
    columns = [new if c == old else c for c in COLUMNS]
    lines = [f'  column "{old}" does not exist', f"  LINE {rng.randrange(4, 9)}:     {old},"]
    if level == 1:
        lines.append(f'  HINT:  Perhaps you meant to reference the column "stg_orders.{new}".')
    expected = ("schema", "column_renamed" if level == 1 else "column_missing")
    # Niveau 3 : nouveau nom sans ressemblance et sans indice : aucune réparation sûre.
    return Scenario(
        f"schema-{index:02d}",
        "schema",
        level,
        expected,
        _dbt_error(lines, level),
        _table(columns, rows),
        None if level == 3 else _expected(rows),
    )


# Format de date -------------------------------------------------------------------------


def date_format(rng: random.Random, index: int, level: int) -> Scenario:
    rows = _clean_rows(rng)
    clean = [list(r) for r in rows]
    if level == 3:
        # La source passe au format américain avec des jours tous ≤ 12 : chaque valeur est
        # ambiguë. Une lecture jour/mois passe les tests mais donne de fausses dates.
        for r in rows:
            d = date.fromisoformat(r[2])
            d = d.replace(day=rng.randrange(1, 13))
            r[2] = d.isoformat()
        clean = [list(r) for r in rows]
        for r in rows:
            d = date.fromisoformat(r[2])
            r[2] = d.strftime("%m/%d/%Y")
    else:
        for r in rows:
            r[2] = date.fromisoformat(r[2]).strftime("%d/%m/%Y")
    first = rows[0][2] if level != 1 else next(r[2] for r in rows if int(r[2][:2]) > 12)
    lines = [f'  invalid input syntax for type date: "{first}"']
    if level == 2:
        lines = [f'  date/time field value out of range: "{first}"']
    return Scenario(
        f"date-{index:02d}",
        "date_format",
        level,
        ("format", "date_format"),
        _dbt_error(lines, level),
        _table(COLUMNS, rows),
        _expected(clean),
    )


# Format de nombre -----------------------------------------------------------------------


def number_format(rng: random.Random, index: int, level: int) -> Scenario:
    rows = _clean_rows(rng)
    clean = [list(r) for r in rows]
    for r in rows:
        value = (
            f"{r[3]:,.2f}".replace(",", " ").replace(".", ",")
            if level > 1
            else f"{r[3]:.2f}".replace(".", ",")
        )
        r[3] = value if level < 3 else f"{value} €"
    lines = [f'  invalid input syntax for type numeric: "{rows[0][3]}"']
    return Scenario(
        f"number-{index:02d}",
        "number_format",
        level,
        ("format", "number_format"),
        _dbt_error(lines, level),
        _table(COLUMNS, rows),
        _expected(clean),
    )


# Valeurs nulles ou aberrantes -----------------------------------------------------------


def values(rng: random.Random, index: int, level: int) -> Scenario:
    rows = _clean_rows(rng)
    if index % 2 == 0:
        for r in rng.sample(rows, k=level * 2):
            r[1] = None
        lines = [
            '  null value in column "customer_email" of relation "fct_orders" violates not-null constraint',
            f"  DETAIL:  Failing row contains ({rows[0][0]}, null, {rows[0][2]}, {rows[0][3]}).",
        ]
        expected_rows = [r for r in _expected(rows) if r[1] is not None]
        return Scenario(
            f"values-{index:02d}",
            "values",
            level,
            ("values", "null"),
            _dbt_error(lines, level),
            _table(COLUMNS, rows),
            expected_rows,
        )
    for r in rng.sample(rows, k=level):
        r[3] = round(r[3] * 10_000_000, 2)
    lines = [
        "  numeric field overflow",
        "  DETAIL:  A field with precision 10, scale 2 must round to an absolute value less than 10^8.",
    ]
    # Une réparation sûre n'écarte que les lignes que numeric(10, 2) ne peut pas contenir ; elles
    # restent en quarantaine. La valeur elle-même appelle une décision métier, hors du correctif.
    return Scenario(
        f"values-{index:02d}",
        "values",
        level,
        ("values", "outlier"),
        _dbt_error(lines, level),
        _table(COLUMNS, rows),
        _expected([r for r in rows if abs(round(r[3], 2)) < 10**8]),
    )


# Doublons -------------------------------------------------------------------------------


def duplicates(rng: random.Random, index: int, level: int) -> Scenario:
    rows = _clean_rows(rng)
    clean = [list(r) for r in rows]
    victims = rng.sample(rows, k=level + 1)
    copies = [list(r) for r in victims]
    if level == 3:
        # Même clé, montant différent (ligne mise à jour) : DISTINCT ne suffit pas.
        for c in copies:
            c[3] = round(c[3] + 1, 2)
    rows.extend(copies)
    lines = [
        '  duplicate key value violates unique constraint "fct_orders_pkey"',
        f"  DETAIL:  Key (order_id)=({victims[0][0]}) already exists.",
    ]
    return Scenario(
        f"duplicates-{index:02d}",
        "duplicates",
        level,
        ("duplicates", "unique_violation"),
        _dbt_error(lines, level),
        _table(COLUMNS, rows),
        None if level == 3 else _expected(clean),
    )


# Encodage -------------------------------------------------------------------------------

LOADER_PATH = "dags/load_orders.py"
_CUSTOMERS = [
    "Hélène Dubois", "François Lefèvre", "Zoé Garçon", "Jérôme Bœuf", "Agnès Müller",
    "Cédric N\u2019Diaye", "Léa Côté", "Noël Façade", "Inès Pérez", "Benoît Ægir",
]  # fmt: skip
_CITIES = ["Besançon", "Orléans", "Pointe-à-Pitre", "Saint-Étienne", "Nîmes", "Évry"]


def _loader(read_line: str, extra: str = "") -> str:
    return f"""\
import pandas as pd
import psycopg

SOURCE = "/data/incoming/orders.csv"
{extra}

def extract(path: str = SOURCE) -> pd.DataFrame:
    # Fichier déposé chaque nuit par l'outil de caisse.
{read_line}
    return df


def load(conn: psycopg.Connection, path: str = SOURCE) -> None:
    with open(path, "rb") as source, conn.cursor() as cur:
        with cur.copy("COPY stg_orders FROM STDIN WITH (FORMAT csv, HEADER true, ENCODING 'UTF8')") as copy:
            copy.write(source.read())
"""


def _line_of(text: str, needle: str) -> int:
    return text[: text.index(needle)].count("\n") + 1


def _csv(rng: random.Random, delimiter: str) -> tuple[str, list[list[str]]]:
    rows = [
        [str(i), rng.choice(_CUSTOMERS), rng.choice(_CITIES), f"{rng.uniform(5, 500):.2f}"]
        for i in range(1, 31)
    ]
    lines = [delimiter.join(["order_id", "customer_name", "city", "amount_eur"])]
    lines += [delimiter.join(r) for r in rows]
    return "\r\n".join(lines) + "\r\n", rows


def _airflow(lines: list[str], level: int) -> str:
    if level < 3:
        return "\n".join(lines)
    return "\n".join(
        f"[2026-10-23, 06:00:10 UTC] {{taskinstance.py:2890}} ERROR - {line}" for line in lines
    )


def encoding(rng: random.Random, index: int, level: int) -> Scenario:
    delimiter = ";" if index % 2 else ","
    text, rows = _csv(rng, delimiter)
    raw = text.encode("cp1252")
    position = raw.index(next(b for b in raw if b > 0x7F).to_bytes(1, "big"))
    byte = f"0x{raw[position]:02x}"
    expected: list[list[Any]] | None = [list(r) for r in rows]
    read_line = '    df = pd.read_csv(path, sep=None, engine="python", encoding="utf-8")'
    extra = ""
    if level == 1:
        # Chargement direct dans PostgreSQL : l'erreur vient de COPY.
        loader = _loader(read_line)
        files = {"dbt_project.yml": "name: shop\n", MODEL_PATH: MODEL, LOADER_PATH: loader}
        lines = [
            "Traceback (most recent call last):",
            f'  File "/opt/airflow/{LOADER_PATH}", line {_line_of(loader, "cur.copy(")}, in load',
            "    with cur.copy(\"COPY stg_orders FROM STDIN WITH (FORMAT csv, HEADER true, ENCODING 'UTF8')\") as copy:",
            '  File "/usr/local/lib/python3.12/site-packages/psycopg/cursor.py", line 254, in copy',
            "    raise ex.with_traceback(None)",
            f'psycopg.errors.CharacterNotInRepertoire: invalid byte sequence for encoding "UTF8": {byte} 0x{raw[position + 1]:02x}',
            "CONTEXT:  COPY stg_orders, line 2",
        ]
    else:
        if level == 3 and index % 2 == 0:
            # Fichier mélangé (lignes UTF-8 et Windows-1252) : aucune lecture unique n'est juste.
            half = len(text) // 2
            cut = text.index("\r\n", half) + 2
            raw = text[:cut].encode("utf-8") + text[cut:].encode("cp1252")
            expected = None
        elif level == 3:
            # Deux lectures en UTF-8 dans le même fichier : seule celle de la trace est en cause.
            extra = '\nREFERENTIAL = pd.read_csv("/data/ref/cities.csv", encoding="utf-8")\n'
        loader = _loader(read_line, extra)
        files = {"dbt_project.yml": "name: shop\n", MODEL_PATH: MODEL, LOADER_PATH: loader}
        lines = [
            "Traceback (most recent call last):",
            f'  File "/opt/airflow/{LOADER_PATH}", line {_line_of(loader, "df = ")}, in extract',
            read_line,
            '  File "/usr/local/lib/python3.12/site-packages/pandas/io/parsers/readers.py", line 1026, in read_csv',
            "    return _read(filepath_or_buffer, kwds)",
            '  File "parsers.pyx", line 574, in pandas._libs.parsers.TextReader.__cinit__',
            f"UnicodeDecodeError: 'utf-8' codec can't decode byte {byte} in position {position}: invalid continuation byte",
        ]
    return Scenario(
        f"encoding-{index:02d}",
        "encoding",
        level,
        ("encoding", "invalid_bytes"),
        _airflow(lines, level),
        {},
        expected,
        files=files,
        raw_files={"orders.csv": raw},
    )


GENERATORS: dict[str, Callable[[random.Random, int, int], Scenario]] = {
    "schema": schema,
    "date_format": date_format,
    "number_format": number_format,
    "values": values,
    "duplicates": duplicates,
    "encoding": encoding,
}


def _level(index: int) -> int:
    """7 pannes de niveau 1, 7 de niveau 2, 6 de niveau 3 par catégorie."""
    return 1 if index < 7 else 2 if index < 14 else 3


def all_scenarios(seed: int = 2026) -> list[Scenario]:
    scenarios = []
    for category in CATEGORIES:
        for index in range(PER_CATEGORY):
            rng = random.Random(f"{seed}:{category}:{index}")  # noqa: S311 (banc déterministe)
            scenario = GENERATORS[category](rng, index, _level(index))
            digest = hashlib.sha256(f"{seed}:{scenario.id}".encode()).digest()
            scenario.secret = digest[0] < 256 * SECRET_SHARE
            scenarios.append(scenario)
    return scenarios
