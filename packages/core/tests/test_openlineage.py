"""Lignée OpenLineage (F-31) : graphe borné, cycles, rattachement aux pipelines."""

from core_factories import make_tenant

from autorepair_core import openlineage, pipelines
from autorepair_core.db import Database
from autorepair_core.openlineage import RunEvent
from autorepair_core.tenancy.models import Actor


def event(job: str, inputs: list[str], outputs: list[str]) -> RunEvent:
    return RunEvent.model_validate(
        {
            "job": {"namespace": "dbt", "name": job},
            "inputs": [{"namespace": "pg", "name": n} for n in inputs],
            "outputs": [{"namespace": "pg", "name": n} for n in outputs],
        }
    )


async def test_cycles_end_and_jobs_point_to_pipelines(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    source = await pipelines.create_pipeline(
        db, tid, actor, name="Ventes", orchestrator="dbt", external_id="sales"
    )
    reader = await pipelines.create_pipeline(
        db, tid, actor, name="Marges", orchestrator="dbt", external_id="margins"
    )
    # sales -> a -> margins -> b -> sales : un cycle, parcouru une seule fois.
    await openlineage.record(db, tid, event("sales", ["b"], ["a"]))
    await openlineage.record(db, tid, event("margins", ["a"], ["b"]))
    await openlineage.record(db, tid, event("margins", ["a"], ["b"]))  # rejoué : sans doublon

    impact = await openlineage.downstream(db, tid, source.id)

    assert [d.name for d in impact.datasets] == ["a", "b"]
    assert [(j.name, j.pipeline_id) for j in impact.jobs] == [("margins", reader.id)]
    assert not impact.truncated

    other = await make_tenant(db)
    lone = await pipelines.create_pipeline(
        db, other.tenant.id, Actor(type="user", id=other.owner.id),
        name="Ventes", orchestrator="dbt", external_id="sales",
    )  # fmt: skip
    # Lignée d'un autre tenant invisible.
    assert (await openlineage.downstream(db, other.tenant.id, lone.id)).job is None
