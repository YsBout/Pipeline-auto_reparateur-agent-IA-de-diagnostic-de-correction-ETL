# ruff: noqa: E501
import asyncio
import json
import subprocess

import pytest

from autorepair_core.fixes.models import FixForm
from autorepair_core.sandbox import job as jobs
from autorepair_core.sandbox.job import SampleTable, UnsupportedJobError
from autorepair_core.sandbox.runners import LocalRunner

BEFORE = (
    "{{ config(materialized='table') }}\nselect order_id, amount_eur from {{ ref('stg_orders') }}\n"
)
AFTER = "{{ config(materialized='table') }}\nselect order_id, amount as amount_eur from {{ ref('stg_orders') }}\n"
FAILING = {"stg_orders": SampleTable(columns=["order_id", "amount"], rows=[[1, 10.5], [2, 3.0]])}
HEALTHY = {"stg_orders": SampleTable(columns=["order_id", "amount_eur"], rows=[[1, 10.5]])}


def rename_job(**kw: object) -> dict[str, object]:
    return jobs.build_job(
        form=FixForm.CODE,
        changes=[{"path": "models/fct_orders.sql", "before": BEFORE, "after": AFTER}],
        parameters={},
        tables=FAILING,
        **kw,  # type: ignore[arg-type]
    )


def test_dbt_rendering_and_translation() -> None:
    assert jobs.to_duckdb(
        "select to_date(d, 'DD/MM/YYYY') as x from {{ source('raw', 'orders') }}", "postgres"
    ) == ("SELECT CAST(STRPTIME(d, '%d/%m/%Y') AS DATE) AS x FROM orders")
    with pytest.raises(UnsupportedJobError):
        jobs.to_duckdb("select {{ dbt_utils.star(ref('a')) }} from a", "postgres")
    with pytest.raises(UnsupportedJobError):
        jobs.to_duckdb("select 1; select 2", "postgres")


@pytest.mark.parametrize(
    ("tables", "message"),
    [
        ({}, "aucun échantillon"),
        ({"bad name": SampleTable(columns=["a"], rows=[])}, "invalide"),
        ({"t": SampleTable(columns=["a", "b"], rows=[[1]])}, "incohérente"),
        ({n: SampleTable(columns=["a"], rows=[[1]] * 60_000) for n in ("t", "u")}, "100000"),
    ],
)
def test_samples_are_checked(tables: dict[str, SampleTable], message: str) -> None:
    with pytest.raises(UnsupportedJobError, match=message):
        jobs.check_sample(tables)


def test_python_fixes_are_not_run_yet() -> None:
    with pytest.raises(UnsupportedJobError, match="Python"):
        jobs.build_job(
            form=FixForm.CODE,
            changes=[{"path": "etl/load.py", "before": "a", "after": "b"}],
            parameters={},
            tables=FAILING,
        )


async def test_rename_fix_is_proven() -> None:
    report = await LocalRunner(timeout=60).run(rename_job(healthy_tables=HEALTHY))

    checks = {c["name"]: c["passed"] for c in report["checks"]}
    assert checks == {
        "reproduction": True,
        "corrected_model_runs": True,
        "output_schema": True,
        "no_regression": False,
    }
    # Sur les données saines (ancienne colonne), le modèle corrigé échoue : c'est attendu
    # d'un renommage, et le rapport le dit au lieu de le cacher.
    assert report["passed"] is False


async def test_rename_fix_passes_with_matching_healthy_sample() -> None:
    healthy = {"stg_orders": SampleTable(columns=["order_id", "amount"], rows=[[1, 10.5]])}
    job = rename_job(healthy_tables=healthy)
    job["models"][0]["before"] = jobs.to_duckdb(
        "select order_id, amount as amount_eur from {{ ref('stg_orders') }}", "postgres"
    )  # type: ignore[index]
    report = await LocalRunner(timeout=60).run(job)
    assert report["passed"] is True
    assert report["inputs"] == {"stg_orders": {"columns": ["order_id", "amount"], "row_count": 2}}
    assert report["outputs"]["after"]["columns"] == ["order_id", "amount_eur"]
    assert report["outputs"]["after"]["sample_rows"] == [[1, 10.5], [2, 3.0]]


async def test_quarantine_conserves_rows_and_removes_nulls() -> None:
    before = "select order_id, email from {{ ref('customers') }}"
    kept = "select order_id, email from {{ ref('customers') }}\nwhere email is not null"
    quarantined = "select order_id, email from {{ ref('customers') }}\nwhere email is null"
    job = jobs.build_job(
        form=FixForm.QUARANTINE,
        changes=[
            {"path": "models/c.sql", "before": before, "after": kept},
            {"path": "models/c__quarantine.sql", "before": None, "after": quarantined},
        ],
        parameters={"quarantine_model": "models/c__quarantine.sql"},
        tables={
            "customers": SampleTable(columns=["order_id", "email"], rows=[[1, "a@x.fr"], [2, None]])
        },
        assertions=jobs.assertions_for("values", "null", {"column": "email"}),
    )

    report = await LocalRunner(timeout=60).run(job)

    checks = {c["name"]: c for c in report["checks"]}
    assert report["passed"] is True
    assert checks["no_row_lost"]["passed"] is True
    assert checks["no_row_lost"]["detail"] == "1 gardées + 1 en quarantaine sur 2"
    assert checks["not_null"]["passed"] is True
    assert checks["reproduction"]["passed"] is False  # la panne survient au chargement


async def test_failing_fix_is_reported() -> None:
    job = jobs.build_job(
        form=FixForm.CODE,
        changes=[{"path": "m.sql", "before": "select a from t", "after": "select missing from t"}],
        parameters={},
        tables={"t": SampleTable(columns=["a"], rows=[[1]])},
    )
    report = await LocalRunner(timeout=60).run(job)
    assert report["passed"] is False
    [runs] = [c for c in report["checks"] if c["name"] == "corrected_model_runs"]
    assert runs["passed"] is False and "missing" in runs["detail"]


async def test_duplicates_assertion() -> None:
    job = jobs.build_job(
        form=FixForm.CODE,
        changes=[{"path": "m.sql", "before": "select a from t", "after": "select a from t"}],
        parameters={},
        tables={"t": SampleTable(columns=["a"], rows=[[1], [1]])},
        assertions=jobs.assertions_for("duplicates", "unique_violation", {}),
    )
    report = await LocalRunner(timeout=60).run(job)
    [check] = [c for c in report["checks"] if c["name"] == "no_duplicate_rows"]
    assert check == {"name": "no_duplicate_rows", "passed": False, "detail": "1 ligne(s) en double"}


@pytest.mark.parametrize(("kept_filter", "passed"), [("amount < 100", True), ("true", False)])
async def test_outliers_are_checked_against_the_type_bounds(kept_filter: str, passed: bool) -> None:
    before = "select order_id, amount from {{ ref('orders') }}"
    bounds = {"kind": "numeric", "exponent": 2, "scale": 0}
    job = jobs.build_job(
        form=FixForm.QUARANTINE,
        changes=[
            {"path": "models/o.sql", "before": before, "after": f"{before}\nwhere {kept_filter}"},
            {
                "path": "models/o__quarantine.sql",
                "before": None,
                "after": f"{before}\nwhere not ({kept_filter})",
            },
        ],
        parameters={"quarantine_model": "models/o__quarantine.sql"},
        tables={"orders": SampleTable(columns=["order_id", "amount"], rows=[[1, 10.0], [2, 5e3]])},
        assertions=jobs.assertions_for(
            "values", "outlier", {}, {"column": "amount", "bounds": bounds}
        ),
    )

    report = await LocalRunner(timeout=60).run(job)

    checks = {c["name"]: c for c in report["checks"]}
    assert checks["within_bounds"]["passed"] is passed
    assert report["passed"] is passed


async def test_local_runner_works_without_asyncio_subprocesses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sous Windows, la boucle de `uvicorn --reload` ne crée pas de sous-processus : la sandbox
    locale ne doit pas en dépendre (sinon l'agent reste bloqué à l'étape de test)."""

    def unsupported(*args: object, **kwargs: object) -> None:
        raise NotImplementedError

    monkeypatch.setattr(asyncio, "create_subprocess_exec", unsupported)
    report = await LocalRunner(timeout=60).run(rename_job())
    checks = {c["name"]: c["passed"] for c in report["checks"]}
    assert checks["reproduction"] is True and checks["corrected_model_runs"] is True


async def test_local_runner_speaks_utf8_whatever_the_code_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sous Windows, le sous-processus écrirait sinon en cp1252 : « è » devient 0xe8 et le
    rapport ne se relit plus (UnicodeDecodeError dans le banc de pannes)."""
    calls: list[list[str]] = []
    real_run = subprocess.run

    def spy(args: list[str], **kwargs: object) -> object:
        calls.append(args)
        return real_run(args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess, "run", spy)
    job = rename_job()
    job["tables"]["stg_orders"]["rows"] = [[1, "crème brûlée"]]  # type: ignore[index]
    report = await LocalRunner(timeout=60).run(job)
    assert calls and calls[0][1:4] == ["-I", "-X", "utf8"]
    assert "crème brûlée" in json.dumps(report, ensure_ascii=False)
