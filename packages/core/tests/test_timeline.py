"""Chronologie d'un incident : ses événements et ceux de ses correctifs, dans l'ordre."""

from uuid import uuid4

from core_factories import make_tenant
from test_repair import REPO, diagnosed_incident

from autorepair_core.agent import repair
from autorepair_core.db import Database
from autorepair_core.detection import service as detection


async def test_timeline_follows_the_incident_and_its_fixes(db: Database) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id
    incident_id = await diagnosed_incident(db, created)
    fixed = await repair.fix_step(db, tid, incident_id, REPO)
    assert fixed.fix is not None

    events = await detection.incident_timeline(db, tid, created.owner.id, incident_id)

    assert events is not None
    actions = [e.action for e in events]
    assert actions.index("incident.diagnosed") < actions.index("fix.proposed")
    proposed = next(e for e in events if e.action == "fix.proposed")
    assert proposed.fix_id == fixed.fix.id and proposed.actor_type == "system"
    assert set(proposed.data) <= detection.TIMELINE_KEYS
    # Un incident inconnu n'a pas de chronologie.
    assert await detection.incident_timeline(db, tid, created.owner.id, uuid4()) is None


async def test_timeline_is_scoped_to_the_tenant(db: Database) -> None:
    created = await make_tenant(db)
    incident_id = await diagnosed_incident(db, created)
    stranger = await make_tenant(db)
    assert (
        await detection.incident_timeline(db, stranger.tenant.id, stranger.owner.id, incident_id)
        is None
    )
