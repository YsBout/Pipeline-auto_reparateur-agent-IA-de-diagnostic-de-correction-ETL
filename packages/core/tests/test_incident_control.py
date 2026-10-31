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
