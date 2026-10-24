# ruff: noqa: E501 (messages d'erreur réels, gardés sur une ligne)
import pytest

from autorepair_core.agent.qualify import RULES, Category, qualify

# (type d'erreur, message, catégorie, sous-catégorie, élément de preuve attendu)
CASES = [
    (
        "UnicodeDecodeError",
        "'utf-8' codec can't decode byte 0xe9 in position 10: invalid continuation byte",
        Category.ENCODING,
        "invalid_bytes",
        ("encoding", "utf-8"),
    ),
    (
        "PostgresError",
        'invalid byte sequence for encoding "UTF8": 0xe9 0x74',
        Category.ENCODING,
        "invalid_bytes",
        ("encoding", "UTF8"),
    ),
    (
        "UniqueViolation",
        'duplicate key value violates unique constraint "orders_pkey"',
        Category.DUPLICATES,
        "unique_violation",
        ("constraint", "orders_pkey"),
    ),
    (
        "IntegrityError",
        "(1062, \"Duplicate entry '42' for key 'PRIMARY'\")",
        Category.DUPLICATES,
        "unique_violation",
        ("value", "42"),
    ),
    (
        "SchemaError",
        "series 'order_id' contains duplicate values: {3: 17}",
        Category.DUPLICATES,
        "duplicate_rows",
        None,
    ),
    (
        "ValueError",
        "time data '23/10/2026' does not match format '%Y-%m-%d'",
        Category.FORMAT,
        "date_format",
        ("expected", "%Y-%m-%d"),
    ),
    (
        "PostgresError",
        'invalid input syntax for type date: "23/10/2026"',
        Category.FORMAT,
        "date_format",
        ("value", "23/10/2026"),
    ),
    (
        "DatetimeFieldOverflow",
        'date/time field value out of range: "13/25/2026"',
        Category.FORMAT,
        "date_format",
        ("value", "13/25/2026"),
    ),
    (
        "ParserError",
        "Unknown string format: 23 oct. 2026 present at position 0",
        Category.FORMAT,
        "date_format",
        None,
    ),
    (
        "ValueError",
        "could not convert string to float: '1 234,50'",
        Category.FORMAT,
        "number_format",
        ("value", "1 234,50"),
    ),
    (
        "ValueError",
        "invalid literal for int() with base 10: '12 €'",
        Category.FORMAT,
        "number_format",
        ("value", "12 €"),
    ),
    (
        "PostgresError",
        'invalid input syntax for type numeric: "12,5"',
        Category.FORMAT,
        "number_format",
        ("type", "numeric"),
    ),
    (
        "NotNullViolation",
        'null value in column "email" of relation "customers" violates not-null constraint',
        Category.VALUES,
        "null",
        ("column", "email"),
    ),
    (
        "SchemaError",
        "non-nullable series 'amount' contains null values",
        Category.VALUES,
        "null",
        ("column", "amount"),
    ),
    (
        "IntCastingNaNError",
        "Cannot convert non-finite values (NA or inf) to integer",
        Category.VALUES,
        "null",
        None,
    ),
    ("NumericValueOutOfRange", "numeric field overflow", Category.VALUES, "outlier", None),
    (
        "SchemaError",
        "Column 'age' failed element-wise validator number 0: <Check in_range: in_range(0, 120)> failure cases: 999",
        Category.VALUES,
        "outlier",
        ("check", "in_range"),
    ),
    (
        "ForeignKeyViolation",
        'insert or update on table "orders" violates foreign key constraint "orders_customer_fk"',
        Category.CONSTRAINT,
        "foreign_key",
        ("constraint", "orders_customer_fk"),
    ),
    (
        "CheckViolation",
        'new row for relation "orders" violates check constraint "amount_positive"',
        Category.CONSTRAINT,
        "check",
        ("constraint", "amount_positive"),
    ),
    (
        "DatatypeMismatch",
        'column "amount" is of type numeric but expression is of type text',
        Category.SCHEMA,
        "type_changed",
        ("actual", "text"),
    ),
    (
        "PostgresError",
        'column "amount" cannot be cast automatically to type integer',
        Category.SCHEMA,
        "type_changed",
        ("expected", "integer"),
    ),
    (
        "dbt.DatabaseError",
        'column "amount_eur" does not exist',
        Category.SCHEMA,
        "column_missing",
        ("column", "amount_eur"),
    ),
    (
        "OperationalError",
        "no such column: client_id",
        Category.SCHEMA,
        "column_missing",
        ("column", "client_id"),
    ),
    (
        "BadRequest",
        "Unrecognized name: client_id at [3:8]",
        Category.SCHEMA,
        "column_missing",
        ("column", "client_id"),
    ),
    (
        "ProgrammingError",
        "000904 (42000): SQL compilation error: error line 1 at position 7 invalid identifier '\"CLIENT_ID\"'",
        Category.SCHEMA,
        "column_missing",
        ("column", "CLIENT_ID"),
    ),
    ("KeyError", "'client_id'", Category.SCHEMA, "column_missing", ("column", "client_id")),
    (
        "KeyError",
        "\"['client_id', 'region'] not in index\"",
        Category.SCHEMA,
        "column_missing",
        ("column", "'client_id', 'region'"),
    ),
    (
        "PostgresError",
        "INSERT has more expressions than target columns",
        Category.SCHEMA,
        "column_added",
        None,
    ),
    (
        "UndefinedTable",
        'relation "staging.orders" does not exist',
        Category.SCHEMA,
        "table_missing",
        ("table", "staging.orders"),
    ),
]


@pytest.mark.parametrize(("error_type", "message", "category", "subcategory", "evidence"), CASES)
def test_rules(
    error_type: str,
    message: str,
    category: Category,
    subcategory: str,
    evidence: tuple[str, str] | None,
) -> None:
    result = qualify(error_type=error_type, message=message)

    assert (result.category, result.subcategory) == (category, subcategory)
    assert result.confidence >= 0.7
    if evidence:
        key, value = evidence
        assert result.evidence[key] == value
    # Explication complète : aucun élément vide laissé dans le texte.
    for gap in ("« »", "()", "  ", " .", " ,"):
        assert gap not in result.cause, result.cause
    assert result.cause.endswith(".")


def test_every_rule_is_exercised() -> None:
    used = {qualify(error_type=t, message=m).rule_id for t, m, *_ in CASES}
    assert used == {rule.id for rule in RULES}


def test_rename_hint_turns_missing_into_renamed() -> None:
    logs = 'ERROR:  column "amount_eur" does not exist\nHINT:  Perhaps you meant to reference the column "orders.amount".'
    result = qualify(
        error_type="dbt.DatabaseError", message='column "amount_eur" does not exist', logs=logs
    )

    assert result.subcategory == "column_renamed"
    assert result.evidence["suggestion"] == "orders.amount"
    assert (
        result.cause
        == "La colonne amount_eur a probablement été renommée en orders.amount dans la source."
    )


def test_bare_quoted_name_needs_a_key_error() -> None:
    # Un nom seul entre apostrophes n'indique une colonne absente que pour une KeyError.
    result = qualify(error_type="ValueError", message="'client_id'")
    assert result.category is Category.UNKNOWN


def test_unknown_error() -> None:
    result = qualify(
        error_type="RuntimeError", message="le serveur a répondu 418", dataset="orders"
    )
    assert result.category is Category.UNKNOWN
    assert result.confidence == 0
    assert result.rule_id is None
    assert result.evidence == {"dataset": "orders"}


def test_signature_ignores_values_but_not_category() -> None:
    a = qualify(
        error_type="PostgresError", message='invalid input syntax for type date: "23/10/2026"'
    )
    b = qualify(
        error_type="PostgresError", message='invalid input syntax for type date: "01/01/2025"'
    )
    c = qualify(error_type="PostgresError", message='invalid input syntax for type numeric: "12,5"')
    assert a.signature == b.signature != c.signature


def test_duplicate_key_columns_from_postgres_detail() -> None:
    logs = (
        'ERROR:  duplicate key value violates unique constraint "orders_pkey"\n'
        "DETAIL:  Key (order_id, line_no)=(42, 1) already exists."
    )
    result = qualify(
        error_type="PostgresError",
        message='duplicate key value violates unique constraint "orders_pkey"',
        logs=logs,
    )
    assert result.evidence["key_columns"] == "order_id,line_no"


def test_outlier_bounds_from_the_error() -> None:
    logs = (
        "ERROR:  numeric field overflow\n"
        "DETAIL:  A field with precision 10, scale 2 must round to an absolute value less than "
        "10^8."
    )
    numeric = qualify(error_type="PostgresError", message="numeric field overflow", logs=logs)
    assert (numeric.subcategory, numeric.evidence["exponent"], numeric.evidence["scale"]) == (
        "outlier",
        "8",
        "2",
    )
    integer = qualify(
        error_type="PostgresError",
        message='value "3000000000" is out of range for type integer',
    )
    assert integer.subcategory == "outlier"
    assert (integer.evidence["type"], integer.evidence["value"]) == ("integer", "3000000000")
