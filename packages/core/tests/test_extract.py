# ruff: noqa: E501
from autorepair_core.detection.extract import (
    ExtractedError,
    detection_signature,
    extract,
    normalize_message,
)

AIRFLOW_LOG = """\
[2026-10-23, 08:00:01 UTC] {taskinstance.py:1234} INFO - Executing load_orders
[2026-10-23, 08:00:02 UTC] {taskinstance.py:2890} ERROR - Task failed with exception
Traceback (most recent call last):
  File "/opt/airflow/dags/orders.py", line 42, in load_orders
    df["customer_id"] = df["client_id"].astype(int)
  File "/usr/local/lib/python3.12/site-packages/pandas/core/frame.py", line 4102, in __getitem__
    indexer = self.columns.get_loc(key)
KeyError: 'client_id'
[2026-10-23, 08:00:02 UTC] {taskinstance.py:1400} INFO - Marking task as FAILED.
"""

PSQL_LOG = """\
COPY 1200
psql:load.sql:12: ERROR:  invalid input syntax for type date: "23/10/2026"
CONTEXT:  COPY staging_orders, line 4, column order_date: "23/10/2026"
"""

DBT_LOG = """\
12:00:01  1 of 3 START sql table model analytics.fct_orders ........ [RUN]
12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)
  column "amount_eur" does not exist
  HINT:  Perhaps you meant to reference the column "orders.amount".
"""


def test_python_traceback_in_airflow_log() -> None:
    error = extract(logs=AIRFLOW_LOG)
    assert error.error_type == "KeyError"
    assert error.message == "'client_id'"
    assert error.traceback is not None
    assert error.traceback.startswith("Traceback (most recent call last):")
    assert error.traceback.endswith("KeyError: 'client_id'")


def test_postgres_error() -> None:
    error = extract(logs=PSQL_LOG)
    assert error.error_type == "PostgresError"
    assert error.message == 'invalid input syntax for type date: "23/10/2026"'


def test_dbt_error_gives_model_as_dataset() -> None:
    error = extract(logs=DBT_LOG)
    assert error.error_type == "dbt.DatabaseError"
    assert error.message == 'column "amount_eur" does not exist'
    assert error.dataset == "fct_orders"


def test_dataset_from_postgres_message() -> None:
    error = extract(
        logs=None,
        error_message='null value in column "email" of relation "crm.customers" violates '
        "not-null constraint",
    )
    assert error.dataset == "crm.customers"


def test_unicode_error() -> None:
    log = (
        "Traceback (most recent call last):\n"
        '  File "x.py", line 1, in <module>\n'
        "UnicodeDecodeError: 'utf-8' codec can't decode byte 0xe9 in position 10: invalid "
        "continuation byte\n"
    )
    assert extract(logs=log).error_type == "UnicodeDecodeError"


def test_explicit_fields_take_precedence() -> None:
    error = extract(
        logs=AIRFLOW_LOG, error_type="ValueError", error_message="explicite", dataset="ds"
    )
    assert (error.error_type, error.message, error.dataset) == ("ValueError", "explicite", "ds")


def test_without_logs_or_message() -> None:
    error = extract(logs=None)
    assert error.message == "échec sans message d'erreur"
    assert error.error_type is None


def test_normalization_drops_variable_values_but_keeps_identifiers() -> None:
    a = normalize_message('invalid input syntax for type date: "23/10/2026" at line 4')
    b = normalize_message('invalid input syntax for type date: "01/02/2025" at line 87')
    assert a == b == 'invalid input syntax for type date: "<v>" at line <n>'
    assert normalize_message("KeyError: 'client_id'") == "KeyError: 'client_id'"
    assert normalize_message(
        "run 3f2b9c1e-1111-4a2b-9c3d-123456789abc at 2026-10-23T08:00:02Z"
    ) == ("run <uuid> at <date>")


def test_signature_groups_repeated_failures() -> None:
    def err(message: str) -> ExtractedError:
        return ExtractedError("PostgresError", message, None, None)

    same_a = detection_signature(err('invalid input syntax for type date: "1/2/2026"'), "load")
    same_b = detection_signature(err('invalid input syntax for type date: "9/9/2026"'), "load")
    other_task = detection_signature(err('invalid input syntax for type date: "1/2/2026"'), "x")
    assert same_a == same_b != other_task


def test_dbt_log_wrapped_by_airflow() -> None:
    log = "\n".join(
        [
            "[2026-10-23, 06:00:10 UTC] {subprocess.py:93} INFO - 06:00:10  Database Error in model fct_orders (models/marts/fct_orders.sql)",
            '[2026-10-23, 06:00:10 UTC] {subprocess.py:93} INFO -   column "amount_eur" does not exist',
            "[2026-10-23, 06:00:10 UTC] {taskinstance.py:2890} ERROR - Task failed with exception",
        ]
    )
    error = extract(logs=log)
    assert (error.error_type, error.message, error.dataset) == (
        "dbt.DatabaseError",
        'column "amount_eur" does not exist',
        "fct_orders",
    )


_P = "[2026-11-27, 19:53:05 UTC] {subprocess.py:106} INFO - "
_BASH_FAILURE = """\
[2026-11-27, 19:53:06 UTC] {taskinstance.py:3313} ERROR - Task failed with exception
Traceback (most recent call last):
  File "/home/airflow/.local/lib/python3.12/site-packages/airflow/operators/bash.py", line 276, in execute
    raise AirflowException(
airflow.exceptions.AirflowException: Bash command failed. The command returned a non-zero exit code 1.
[2026-11-27, 19:53:06 UTC] {taskinstance.py:1226} INFO - Marking task as FAILED.
"""


def test_bash_failure_gives_the_cause_written_above() -> None:
    # Le BashOperator ne remonte qu'un code de sortie : la cause est dans la sortie de la commande.
    log = (
        f"{_P}ERREUR : clonage impossible de https://github.com/acme/pipeline-etl.git.\n"
        f"{_P}Dépôt privé : renseigner PIPELINE_GIT_TOKEN dans .env\n" + _BASH_FAILURE
    )
    error = extract(logs=log)
    assert (
        error.message == "ERREUR : clonage impossible de https://github.com/acme/pipeline-etl.git."
    )
    assert error.error_type == "airflow.exceptions.AirflowException"
    assert error.traceback is not None and "bash.py" in error.traceback


def test_bash_failure_gives_the_dbt_error_outside_any_model() -> None:
    log = (
        f"{_P}19:53:01  Running with dbt=1.9.4\n"
        f"{_P}19:53:02  Encountered an error:\n"
        f"{_P}Database Error\n"
        f'{_P}  connection to server at "entrepot" (172.18.0.3), port 5432 failed: Connection refused\n'
        + _BASH_FAILURE
    )
    error = extract(logs=log)
    assert error.error_type == "dbt.RuntimeError"
    assert error.message.startswith("Database Error : connection to server")


def test_dbt_model_error_still_wins_over_bash_failure() -> None:
    log = (
        f"{_P}19:53:05    Database Error in model stg_payments (models/staging/stg_payments.sql)\n"
        f'{_P}  invalid input syntax for type numeric: "1,000"\n' + _BASH_FAILURE
    )
    error = extract(logs=log)
    assert (error.error_type, error.dataset) == ("dbt.DatabaseError", "stg_payments")
    assert error.message == 'invalid input syntax for type numeric: "1,000"'
