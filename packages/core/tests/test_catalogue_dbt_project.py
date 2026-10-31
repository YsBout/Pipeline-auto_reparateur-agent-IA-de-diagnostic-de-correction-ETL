"""Catalogue sur un vrai projet dbt (Jaffle Shop) : correctif limité au modèle en panne, lu
depuis une zone brute en texte, et valable sur PostgreSQL (pas seulement dans DuckDB)."""

from autorepair_core.fixes import catalogue
from autorepair_core.fixes.models import context_from_samples
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.sandbox.job import SampleTable

PAYMENTS = (
    "select\n    id as payment_id,\n    order_id,\n    payment_method,\n"
    "    cast(amount as numeric) / 100 as amount\nfrom {{ source('jaffle', 'payments') }}\n"
)
ORDERS = (
    "select\n    id as order_id,\n    user_id as customer_id,\n"
    "    cast(order_date as date) as order_date,\n    status\n"
    "from {{ source('jaffle', 'orders') }}\n"
)
MART = (
    "select o.order_id, coalesce(sum(p.amount), 0) as amount\n"
    "from {{ ref('stg_orders') }} o left join {{ ref('stg_payments') }} p "
    "on p.order_id = o.order_id\ngroup by o.order_id\n"
)
SCHEMA = (
    "version: 2\nmodels:\n  - name: stg_payments\n    columns:\n      - name: amount\n"
    "        data_type: numeric(10, 2)\n"
)
SOURCES = (
    "version: 2\nsources:\n  - name: jaffle\n    tables:\n      - name: payments\n"
    "        columns:\n          - name: amount\n"
)
PROJECT = Workspace(
    {
        "dbt_project.yml": "name: jaffle_shop\n",
        "models/staging/stg_payments.sql": PAYMENTS,
        "models/staging/stg_orders.sql": ORDERS,
        "models/staging/schema.yml": SCHEMA,
        "models/sources.yml": SOURCES,
        "models/marts/fct_orders.sql": MART,
        "scenarios/valeur_aberrante.sql": "update raw.payments set amount = '1' where id = 9;\n",
    }
)


def payments(column: str, values: list[str]) -> dict[str, SampleTable]:
    rows = [[i, i, "credit_card", v] for i, v in enumerate(values, 1)]
    return {
        "payments": SampleTable(columns=["id", "order_id", "payment_method", column], rows=rows)
    }


def problem(category: str, subcategory: str, **evidence: object) -> catalogue.Problem:
    return catalogue.Problem(
        category=category, subcategory=subcategory, evidence=evidence, confidence=0.9
    )


def changed(proposal: catalogue.FixProposal | None) -> dict[str, str]:
    assert proposal is not None
    return {c.path: c.after for c in proposal.changes}


def test_a_renamed_source_column_is_fixed_in_the_failing_model_only() -> None:
    proposal = catalogue.propose(
        problem("schema", "column_missing", column="amount", dataset="stg_payments"),
        PROJECT,
        context_from_samples(payments("amount_cents", ["1000", "2000"])),
    )
    after = changed(proposal)
    # Ni le modèle en aval (il lit la sortie `amount`, gardée par l'alias), ni le contrat du
    # modèle, ni les scripts : seulement le modèle en panne et la déclaration de la source.
    assert set(after) == {"models/staging/stg_payments.sql", "models/sources.yml"}
    assert (
        "cast(amount_cents as numeric) / 100 as amount" in after["models/staging/stg_payments.sql"]
    )
    assert "- name: amount_cents" in after["models/sources.yml"]


def test_a_date_read_by_an_implicit_cast_gets_its_format() -> None:
    orders = {
        "orders": SampleTable(
            columns=["id", "user_id", "order_date", "status"],
            rows=[[1, 1, "14/01/2018", "placed"], [2, 3, "02/02/2018", "shipped"]],
        )
    }
    proposal = catalogue.propose(
        problem("format", "date_format", value="14/01/2018", dataset="stg_orders"),
        PROJECT,
        context_from_samples(orders),
    )
    assert (
        "to_date(order_date, 'DD/MM/YYYY') as order_date"
        in changed(proposal)["models/staging/stg_orders.sql"]
    )


def test_three_digit_groups_are_thousands_separators() -> None:
    assert catalogue.number_normalization(["1,000", "500", "12,500,000"]) == ([","], None)
    assert catalogue.number_normalization(["12,50", "3,00"]) == ([], ",")
    proposal = catalogue.propose(
        problem("format", "number_format", value="1,000", type="numeric", dataset="stg_payments"),
        PROJECT,
        context_from_samples(payments("amount", ["1,000", "500", "2,500"])),
    )
    after = changed(proposal)
    assert list(after) == ["models/staging/stg_payments.sql"]
    assert "replace(amount, ',', '')" in after["models/staging/stg_payments.sql"]


def test_nulls_are_filtered_on_the_input_column_not_the_alias() -> None:
    proposal = catalogue.propose(
        problem("values", "null", column="customer_id", dataset="stg_orders"),
        PROJECT,
        context_from_samples({}),
    )
    after = changed(proposal)
    # PostgreSQL refuse l'alias de sortie dans un WHERE (DuckDB l'accepte).
    assert after["models/staging/stg_orders.sql"].endswith("where user_id is not null\n")


def test_outliers_are_measured_on_the_written_expression() -> None:
    proposal = catalogue.propose(
        problem("values", "outlier", exponent="8", scale="2", dataset="stg_payments"),
        PROJECT,
        context_from_samples(payments("amount", ["1000", "99999999999"])),
    )
    after = changed(proposal)["models/staging/stg_payments.sql"]
    # Montants bruts en texte, en centimes : la limite vaut pour la colonne écrite (/ 100).
    assert "abs(round(CAST(amount AS DECIMAL) / 100, 2)) < 100000000" in after
