# ruff: noqa: E501
"""Le catalogue est jugé sur l'exécution réelle : avant correctif, le modèle échoue sur des
données qui reproduisent la panne ; après, il passe et sa sortie est juste (DuckDB)."""

import re

import duckdb
import pytest

from autorepair_core.fixes import catalogue
from autorepair_core.fixes.catalogue import Problem, infer_date_formats, to_postgres_format
from autorepair_core.fixes.models import FixContext, FixForm
from autorepair_core.fixes.workspace import Workspace

ORDERS_MODEL = """\
{{ config(materialized='table') }}

with orders as (
    select * from {{ ref('stg_orders') }}
)

select
    o.order_id,
    amount_eur,
    o.customer_email
from orders o
where o.amount_eur > 0
"""


def render(model: str) -> str:
    """Rendu minimal du Jinja dbt pour DuckDB."""
    model = re.sub(r"\{\{\s*config\(.*?\)\s*\}\}", "", model)
    return re.sub(r"\{\{\s*ref\('(\w+)'\)\s*\}\}", r"\1", model)


def run(model: str, setup: str) -> list[tuple[object, ...]] | Exception:
    con = duckdb.connect()
    con.execute(setup)
    try:
        relation = con.sql(render(model))
        return [tuple(relation.columns), *sorted(relation.fetchall(), key=str)]
    except duckdb.Error as exc:
        return exc


def dbt_workspace(model: str, **extra: str) -> Workspace:
    return Workspace(
        {"dbt_project.yml": "name: shop\n", "models/marts/fct_orders.sql": model, **extra}
    )


def test_rename_column_keeps_output_names_and_runs() -> None:
    workspace = dbt_workspace(
        ORDERS_MODEL,
        **{"models/staging/sources.yml": "columns:\n  - name: amount_eur\n  - name: order_id\n"},
    )
    problem = Problem(
        "schema", "column_renamed", {"column": "amount_eur", "suggestion": "orders.amount"}, 0.9
    )

    proposal = catalogue.propose(problem, workspace)

    assert proposal is not None and proposal.rule_id == "fix.rename_column"
    assert proposal.form is FixForm.CODE
    [model_change] = [c for c in proposal.changes if c.path.endswith(".sql")]
    assert "    amount as amount_eur,\n" in model_change.after
    assert "where o.amount > 0" in model_change.after
    assert "{{ ref('stg_orders') }}" in model_change.after
    assert "-  - name: amount_eur\n+  - name: amount\n" in proposal.diff

    setup = (
        "create table stg_orders as select * from (values (1, 10.0, 'a@x.fr'), (2, -1.0, 'b@x.fr'))"
        " t(order_id, amount, customer_email)"
    )
    assert isinstance(run(ORDERS_MODEL, setup), duckdb.BinderException)
    assert run(model_change.after, setup) == [
        ("order_id", "amount_eur", "customer_email"),
        (1, 10.0, "a@x.fr"),
    ]


def test_rename_from_observed_columns_without_hint() -> None:
    workspace = Workspace({"etl/load.py": 'df["client_id"] = df["client_id"].astype(int)\n'})
    problem = Problem("schema", "column_missing", {"column": "client_id"}, 0.8)

    proposal = catalogue.propose(
        problem, workspace, FixContext(observed_columns=("client_ident", "order_date", "amount"))
    )

    assert proposal is not None
    assert proposal.changes[0].after == 'df["client_ident"] = df["client_ident"].astype(int)\n'
    assert proposal.confidence == pytest.approx(0.8 * 0.75)


def test_rename_abstains_when_no_target_is_known() -> None:
    workspace = Workspace({"etl/load.py": 'df["client_id"]\n'})
    problem = Problem("schema", "column_missing", {"column": "client_id"}, 0.8)
    assert catalogue.propose(problem, workspace) is None
    ambiguous = FixContext(observed_columns=("client_idx", "client_idy"))
    assert catalogue.propose(problem, workspace, ambiguous) is None


def test_date_format_python_literal() -> None:
    code = 'df["d"] = pd.to_datetime(df["d"], format="%Y-%m-%d")\nTAG = "%Y-%m-%d is ISO"\n'
    workspace = Workspace({"etl/load.py": code})
    problem = Problem(
        "format", "date_format", {"value": "23/10/2026", "expected": "%Y-%m-%d"}, 0.95
    )

    proposal = catalogue.propose(problem, workspace)

    assert proposal is not None and proposal.rule_id == "fix.convert_date_format"
    assert proposal.changes[0].after.splitlines()[0] == (
        'df["d"] = pd.to_datetime(df["d"], format="%d/%m/%Y")'
    )
    assert proposal.changes[0].after.splitlines()[1] == 'TAG = "%Y-%m-%d is ISO"'


def test_date_format_sql_runs() -> None:
    model = "select to_date(raw_date, 'YYYY-MM-DD') as order_date from {{ ref('raw') }}\n"
    problem = Problem("format", "date_format", {"value": "23/10/2026", "type": "date"}, 0.95)

    proposal = catalogue.propose(problem, dbt_workspace(model))

    assert proposal is not None
    patched = proposal.changes[0].after
    assert "to_date(raw_date, 'DD/MM/YYYY')" in patched
    # DuckDB lit les formats strptime : on vérifie la conversion avec l'équivalent Python.
    con = duckdb.connect()
    con.execute("create table raw as select '23/10/2026' as raw_date")
    duck = render(patched).replace(
        "to_date(raw_date, 'DD/MM/YYYY')", "strptime(raw_date, '%d/%m/%Y')::date"
    )
    assert str(con.execute(duck).fetchall()[0][0]) == "2026-10-23"


def test_ambiguous_date_abstains_unless_the_sample_decides() -> None:
    assert infer_date_formats("01/02/2026") == ["%d/%m/%Y", "%m/%d/%Y"]
    workspace = Workspace({"load.py": 'datetime.strptime(v, "%Y-%m-%d")\n'})
    problem = Problem("format", "date_format", {"value": "01/02/2026"}, 0.95)

    # Seule, la valeur se lit au 1er février ou au 2 janvier : deviner serait une fausse
    # correction qui passe les tests.
    assert catalogue.propose(problem, workspace) is None
    all_ambiguous = FixContext(observed_values={"d": ("01/02/2026", "03/04/2026")})
    assert catalogue.propose(problem, workspace, all_ambiguous) is None

    # Une autre valeur de la colonne tranche : 25/12 ne se lit qu'en jour/mois.
    decided = FixContext(observed_values={"d": ("01/02/2026", "25/12/2026")})
    proposal = catalogue.propose(problem, workspace, decided)
    assert proposal is not None and proposal.parameters["format"] == "%d/%m/%Y"


def test_postgres_format_conversion() -> None:
    assert to_postgres_format("%d/%m/%Y %H:%M:%S") == "DD/MM/YYYY HH24:MI:SS"
    assert to_postgres_format("%Y-%m-%dT%H:%M:%S") == 'YYYY-MM-DD"T"HH24:MI:SS'


def test_cast_column_type_runs() -> None:
    model = (
        "select\n    order_id,\n    s.amount,\n    amount_txt as label\nfrom {{ ref('stg') }} s\n"
    )
    problem = Problem(
        "schema",
        "type_changed",
        {"column": "amount", "expected": "numeric", "actual": "text", "dataset": "fct_orders"},
        0.85,
    )

    proposal = catalogue.propose(problem, dbt_workspace(model))

    assert proposal is not None and proposal.rule_id == "fix.cast_column_type"
    patched = proposal.changes[0].after
    assert "    cast(s.amount as numeric) as amount,\n" in patched
    setup = "create table stg as select 1 as order_id, '12.5' as amount, 'x' as amount_txt"
    rows = run(patched, setup)
    assert rows == [("order_id", "amount", "label"), (1, pytest.approx(12.5), "x")]


def test_deduplicate_outer_select_only() -> None:
    model = (
        "with src as (\n    select distinct * from {{ ref('raw_orders') }}\n)\n"
        "select order_id, amount from src\n"
    )
    problem = Problem("duplicates", "unique_violation", {"constraint": "fct_orders_pkey"}, 0.95)

    proposal = catalogue.propose(problem, dbt_workspace(model))

    assert proposal is not None and proposal.rule_id == "fix.deduplicate"
    patched = proposal.changes[0].after
    assert patched.count("distinct") == 2
    assert "select distinct order_id, amount from src" in patched
    setup = "create table raw_orders as select * from (values (1, 5), (1, 5), (2, 7)) t(order_id, amount)"
    assert run(patched, setup) == [("order_id", "amount"), (1, 5), (2, 7)]


def test_deduplicate_abstains_without_target_model() -> None:
    problem = Problem("duplicates", "duplicate_rows", {}, 0.8)
    assert catalogue.propose(problem, dbt_workspace("select 1")) is None


@pytest.mark.parametrize(
    ("model", "kept_clause"),
    [
        (ORDERS_MODEL, "where (o.amount_eur > 0)\n  and customer_email is not null"),
        (
            "select order_id, amount_eur, customer_email from {{ ref('stg_orders') }}\norder by 1\n",
            "\nwhere customer_email is not null\norder by 1",
        ),
    ],
    ids=["where-existant", "sans-where"],
)
def test_quarantine_nulls_loses_no_row(model: str, kept_clause: str) -> None:
    problem = Problem("values", "null", {"column": "customer_email", "dataset": "fct_orders"}, 0.95)

    proposal = catalogue.propose(problem, dbt_workspace(model))

    assert proposal is not None and proposal.form is FixForm.QUARANTINE
    kept, quarantined = proposal.changes
    assert kept_clause in kept.after
    assert quarantined.before is None
    assert quarantined.path == "models/marts/fct_orders__quarantine.sql"

    setup = (
        "create table stg_orders as select * from (values (1, 10.0, 'a@x.fr'), (2, 3.0, NULL),"
        " (3, -1.0, NULL)) t(order_id, amount_eur, customer_email)"
    )
    original = run(model, setup)
    kept_rows, quarantined_rows = run(kept.after, setup), run(quarantined.after, setup)
    assert isinstance(original, list) and isinstance(kept_rows, list)
    assert isinstance(quarantined_rows, list)
    assert all(row[2] is not None for row in kept_rows[1:])
    assert all(row[2] is None for row in quarantined_rows[1:])
    # Rien ne se perd : lignes gardées + écartées = sortie d'origine.
    assert sorted(kept_rows[1:] + quarantined_rows[1:], key=str) == original[1:]


def test_quarantine_requires_a_dbt_project() -> None:
    problem = Problem("values", "null", {"column": "email", "dataset": "customers"}, 0.95)
    workspace = Workspace({"sql/customers.sql": "select email from raw"})
    assert catalogue.propose(problem, workspace) is None


def test_union_queries_are_left_alone() -> None:
    model = "select order_id from {{ ref('a') }}\nunion all\nselect order_id from {{ ref('b') }}\n"
    problem = Problem("duplicates", "unique_violation", {"constraint": "fct_orders_pkey"}, 0.95)
    assert catalogue.propose(problem, dbt_workspace(model)) is None


def test_unknown_problem_has_no_fix() -> None:
    assert catalogue.propose(Problem("unknown", None, {}, 0.0), dbt_workspace("select 1")) is None


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["12,50", "3,00"], ([], ",")),
        (["1 234,50", "12,00"], ([" "], ",")),
        (["1 234,50 €", "9,99 €"], ([" ", "€"], ",")),
        (["1.234,50", "12,00"], (["."], ",")),
        (["12.5", "3"], ([], None)),
        (["12,5", "abc"], None),
        (["1,234.50"], None),
    ],
)
def test_number_normalization(values: list[str], expected: object) -> None:
    assert catalogue.number_normalization(values) == expected


def test_number_format_runs() -> None:
    model = "select\n    order_id,\n    amount\nfrom {{ ref('stg') }}\nwhere amount > 0\n"
    problem = Problem("format", "number_format", {"value": "1 234,50", "type": "numeric"}, 0.95)
    context = FixContext(observed_values={"amount": ("1 234,50", "12,00")})

    proposal = catalogue.propose(problem, dbt_workspace(model), context)

    assert proposal is not None and proposal.rule_id == "fix.convert_number_format"
    patched = proposal.changes[0].after
    assert "    cast(replace(replace(amount, ' ', ''), ',', '.') as numeric) as amount\n" in patched
    setup = "create table stg as select * from (values (1, '1 234,50'), (2, '12,00')) t(order_id, amount)"
    rows = run(patched, setup)
    assert isinstance(rows, list) and [float(r[1]) for r in rows[1:]] == [1234.5, 12.0]


OVERFLOW = {"dataset": "fct_orders", "precision": "10", "scale": "2", "exponent": "8"}


def test_quarantine_outliers_keeps_every_loadable_row() -> None:
    problem = Problem("values", "outlier", OVERFLOW, 0.85)
    context = FixContext(observed_ranges={"order_id": (1, 3), "amount_eur": (-1.0, 5e9)})

    proposal = catalogue.propose(problem, dbt_workspace(ORDERS_MODEL), context)

    assert proposal is not None and proposal.rule_id == "fix.quarantine_outliers"
    assert proposal.form is FixForm.QUARANTINE
    assert proposal.parameters["bounds"] == {"kind": "numeric", "exponent": 8, "scale": 2}
    kept, quarantined = proposal.changes
    setup = (
        "create table stg_orders as select * from (values (1, 10.0, 'a@x.fr'), "
        "(2, 5000000000.0, 'b@x.fr'), (3, 99999999.994, 'c@x.fr'), (4, 99999999.996, 'd@x.fr'), "
        "(5, NULL, 'e@x.fr')) t(order_id, amount_eur, customer_email)"
    )
    original, kept_rows = run(ORDERS_MODEL, setup), run(kept.after, setup)
    quarantined_rows = run(quarantined.after, setup)
    assert isinstance(original, list) and isinstance(kept_rows, list)
    assert isinstance(quarantined_rows, list)
    # 99999999.996 s'arrondit à 10^8 : numeric(10, 2) le refuse aussi.
    assert sorted(row[0] for row in quarantined_rows[1:]) == [2, 4]
    assert sorted(kept_rows[1:] + quarantined_rows[1:], key=str) == original[1:]


def test_integer_outliers_use_the_type_bounds() -> None:
    problem = Problem("values", "outlier", {"dataset": "fct_orders", "type": "integer"}, 0.85)
    context = FixContext(observed_ranges={"order_id": (1, 3e9), "amount_eur": (1.0, 50.0)})

    proposal = catalogue.propose(problem, dbt_workspace(ORDERS_MODEL), context)

    assert proposal is not None
    assert "order_id between -2147483648 and 2147483647" in proposal.changes[0].after


@pytest.mark.parametrize(
    ("evidence", "ranges"),
    [
        # La limite n'est pas dans l'erreur : rien ne dit ce qui est aberrant.
        ({"dataset": "fct_orders"}, {"amount_eur": (1.0, 5e9)}),
        # Aucune valeur de l'échantillon ne dépasse : la cause est ailleurs.
        (OVERFLOW, {"amount_eur": (1.0, 500.0)}),
        # Deux colonnes dépassent : impossible de savoir laquelle a provoqué l'erreur.
        (OVERFLOW, {"amount_eur": (1.0, 5e9), "order_id": (1, 2e8)}),
    ],
    ids=["sans-limite", "rien-ne-depasse", "deux-colonnes"],
)
def test_quarantine_outliers_abstains_when_unsure(
    evidence: dict[str, str], ranges: dict[str, tuple[float, float]]
) -> None:
    problem = Problem("values", "outlier", evidence, 0.85)
    context = FixContext(observed_ranges=ranges)
    assert catalogue.propose(problem, dbt_workspace(ORDERS_MODEL), context) is None
