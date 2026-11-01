"""Pause et relance de l'agent sur un incident, depuis sa page."""

import pytest
from core_factories import make_tenant
from test_repair import REPO, diagnosed_incident

from autorepair_core.agent import failures, repair
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor


async def test_a_paused_incident_waits_until_it_is_relaunched(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    actor = Actor(type="user", id=owner)
    incident_id = await diagnosed_incident(db, created)

    paused = await detection.control_agent(db, tid, actor, incident_id, paused=True)
    assert paused.agent_paused_at is not None
    assert (await repair.fix_step(db, tid, incident_id, REPO)).outcome == "agent_paused"

    await failures.record(db, tid, incident_id, "corriger-1", RuntimeError("panne"))
    relaunched = await detection.control_agent(db, tid, actor, incident_id, paused=False)
    assert relaunched.agent_paused_at is None and relaunched.agent_error is None
    assert (await repair.fix_step(db, tid, incident_id, REPO)).outcome == "proposed"
    actions = [e.action for e in await audit.list_events(db, tid, owner)]
    assert "incident.agent_paused" in actions and "incident.agent_relaunched" in actions

    # Une fois l'incident clos, il n'y a plus rien à mettre en pause.
    async with db.tenant(tid) as conn:
        await conn.execute(
            "update app.incidents set status = 'resolved' where id = %s", (incident_id,)
        )
    with pytest.raises(detection.IncidentControlError, match="fini"):
        await detection.control_agent(db, tid, actor, incident_id, paused=True)


async def test_an_incident_is_deleted_with_its_fixes_but_not_its_runs(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    actor = Actor(type="user", id=owner)
    incident_id = await diagnosed_incident(db, created)
    assert (await repair.fix_step(db, tid, incident_id, REPO)).outcome == "proposed"

    # Correctif soumis : la Pull Request ouverte deviendrait orpheline.
    async with db.tenant(tid) as conn:
        await conn.execute(
            "update app.incidents set status = 'awaiting_validation' where id = %s", (incident_id,)
        )
    with pytest.raises(detection.IncidentControlError, match="attend une décision"):
        await detection.delete_incident(db, tid, actor, incident_id)
    async with db.tenant(tid) as conn:
        await conn.execute(
            "update app.incidents set status = 'rejected' where id = %s", (incident_id,)
        )

    await detection.delete_incident(db, tid, actor, incident_id)
    assert await detection.list_incidents(db, tid, owner) == []
    async with db.tenant(tid) as conn:
        fixes = await (await conn.execute("select count(*) as n from app.fixes")).fetchone()
        runs = await (await conn.execute("select count(*) as n from app.runs")).fetchone()
    assert fixes is not None and fixes["n"] == 0
    assert runs is not None and runs["n"] == 1
    event = (await audit.list_events(db, tid, owner))[-1]
    assert (event.action, event.data["status"], event.data["fixes"]) == (
        "incident.deleted",
        "rejected",
        1,
    )
    with pytest.raises(detection.IncidentControlError, match="introuvable"):
        await detection.delete_incident(db, tid, actor, incident_id)


async def test_a_selection_keeps_the_incidents_awaiting_a_decision(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    waiting = await diagnosed_incident(db, created)
    async with db.tenant(tid) as conn:
        await conn.execute(
            "update app.incidents set status = 'awaiting_validation' where id = %s", (waiting,)
        )

    deleted, refused = await detection.delete_incidents(db, tid, actor, [waiting, waiting])

    assert deleted == [] and list(refused) == [waiting]
    assert "attend une décision" in refused[waiting]
