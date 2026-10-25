"""Banc d'injection de pannes du client (F-36) : ses modèles, son échantillon, la vraie sandbox."""

import os
from pathlib import Path

import pytest
from core_factories import make_tenant

from autorepair_core import demo
from autorepair_core.agent import bench
from autorepair_core.connectors import service as connectors
from autorepair_core.db import Database
from autorepair_core.fixes.repository import LocalDirectories
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.sandbox.job import SampleTable
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy.models import Actor

MODEL = """{{ config(materialized='table') }}
select
    order_id,
    customer_email,
    to_date(order_date, 'YYYY-MM-DD') as order_date,
    amount_eur::numeric as amount_eur
from {{ ref('stg_orders') }}
where amount_eur > 0
"""


def test_scenarios_follow_the_model_and_its_sample() -> None:
    rows = [[i, f"c{i}@x.fr", f"2026-03-{10 + i:02d}", 5.5 + i] for i in range(1, 9)]
    tables = {
        "stg_orders": SampleTable(
            columns=["order_id", "customer_email", "order_date", "amount_eur", "unused"],
            rows=[[*r, "x"] for r in rows],
        )
    }
    scenarios = bench.scenarios_for("models/marts/fct_orders.sql", MODEL, tables)
    kinds = {s.id.split(":")[0] for s in scenarios}
    assert kinds == {"schema-1", "schema-2", "values-null", "date", "number"}
    assert not any("unused" in s.id for s in scenarios)  # colonne non lue : aucune panne
    # La source n'est jamais touchée : seule une copie de l'échantillon porte la panne.
    assert tables["stg_orders"].columns[0] == "order_id"
    assert bench.scenarios_for("models/marts/fct_orders.sql", MODEL, tables) == scenarios


async def test_bench_scores_the_agent_without_false_corrections() -> None:
    rows = [
        [i, f"c{i}@x.fr", f"2026-0{1 + i % 9}-{10 + i % 18:02d}", round(5 + i * 3.7, 2)]
        for i in range(1, 21)
    ]
    tables = {
        "stg_orders": SampleTable(
            columns=["order_id", "customer_email", "order_date", "amount_eur"], rows=rows
        )
    }
    workspace = Workspace({"dbt_project.yml": "name: shop\n", "models/marts/fct_orders.sql": MODEL})

    async def sampler(relations: list[str]) -> dict[str, SampleTable]:
        assert relations == ["stg_orders"]
        return tables

    summary = await bench.run_bench(workspace, sampler, LocalRunner(timeout=60))

    assert summary.count == 14 and summary.false_correction_rate == 0
    assert summary.repair_rate >= 0.8
    repaired = {r.rule_id for r in summary.results if r.outcome == "repaired"}
    assert {"fix.rename_column", "fix.quarantine_nulls", "fix.convert_date_format"} <= repaired


async def test_bench_run_on_a_tenant_pipeline(db: Database, admin_url: str, tmp_path: Path) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    password = demo.prepare_source(admin_url)
    setup = await demo.prepare_tenant(db, store, tid, owner, admin_url, password)
    healthy = tmp_path / demo.REPOSITORY / "models" / "marts"
    healthy.mkdir(parents=True)
    (tmp_path / demo.REPOSITORY / "dbt_project.yml").write_text("name: shop\n")
    (healthy / "fct_orders.sql").write_text(
        "select order_id, amount::numeric as amount from {{ ref('stg_orders') }} where amount > 0\n"
    )

    run = await bench.request_run(db, tid, Actor(type="user", id=owner), setup.pipeline_id)
    with pytest.raises(bench.BenchBusyError):
        await bench.request_run(db, tid, Actor(type="user", id=owner), setup.pipeline_id)

    async def sampler(pipeline_id, tables):  # type: ignore[no-untyped-def]
        return await connectors.fetch_sample(db, store, tid, pipeline_id, tables)

    record = await bench.execute_run(
        db, tid, run.id, LocalDirectories(tmp_path), sampler, LocalRunner(timeout=60)
    )
    assert record is not None and record.status == "done", record
    assert record.summary is not None and record.summary.count >= 4
    assert record.summary.false_correction_rate == 0
    [listed] = await bench.list_runs(db, tid, owner, setup.pipeline_id)
    assert listed.id == run.id and listed.summary is not None
    # Déjà exécuté : sans effet.
    assert (
        await bench.execute_run(
            db, tid, run.id, LocalDirectories(tmp_path), sampler, LocalRunner(timeout=60)
        )
        is None
    )
