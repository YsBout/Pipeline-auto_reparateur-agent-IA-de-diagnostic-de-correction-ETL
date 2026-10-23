import pytest
from core_factories import make_tenant

from autorepair_core import pipelines
from autorepair_core.db import Database
from autorepair_core.pipelines import AutonomyLevel, AutonomyNotAvailableError
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor


async def test_create_and_update_pipeline(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)

    pipeline = await pipelines.create_pipeline(
        db, tid, actor, name="Commandes", orchestrator="airflow", external_id="orders_daily"
    )
    assert pipeline.autonomy_level is AutonomyLevel.SUGGESTION
    assert not pipeline.agent_paused

    updated = await pipelines.update_pipeline(
        db, tid, actor, pipeline.id, autonomy_level=AutonomyLevel.OBSERVATION, agent_paused=True
    )
    assert updated.autonomy_level is AutonomyLevel.OBSERVATION
    assert updated.agent_paused

    [event] = [
        e
        for e in await audit.list_events(db, tid, created.owner.id)
        if e.action == "pipeline.updated"
    ]
    assert event.data == {
        "autonomy_level": {"avant": 1, "après": 0},
        "agent_paused": {"avant": False, "après": True},
    }


@pytest.mark.parametrize("level", [AutonomyLevel.LIGHT_VALIDATION, AutonomyLevel.AUTO_APPLY])
async def test_levels_2_and_3_are_not_available_yet(db: Database, level: AutonomyLevel) -> None:
    created = await make_tenant(db)
    actor = Actor(type="user", id=created.owner.id)
    with pytest.raises(AutonomyNotAvailableError):
        await pipelines.create_pipeline(
            db,
            created.tenant.id,
            actor,
            name="x",
            orchestrator="dbt",
            external_id="x",
            autonomy_level=level,
        )
    pipeline = await pipelines.create_pipeline(
        db, created.tenant.id, actor, name="y", orchestrator="dbt", external_id="y"
    )
    with pytest.raises(AutonomyNotAvailableError):
        await pipelines.update_pipeline(
            db, created.tenant.id, actor, pipeline.id, autonomy_level=level
        )


async def test_kill_switches(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    pipeline = await pipelines.create_pipeline(
        db, tid, actor, name="p", orchestrator="webhook", external_id="p"
    )

    async def active() -> bool:
        async with db.tenant(tid) as conn:
            return await pipelines.agent_is_active(conn, pipeline.id)

    assert await active()
    await pipelines.set_tenant_agent_paused(db, tid, actor, True)
    assert not await active()
    await pipelines.set_tenant_agent_paused(db, tid, actor, False)
    await pipelines.update_pipeline(db, tid, actor, pipeline.id, agent_paused=True)
    assert not await active()
