import secrets
from uuid import UUID

from core_factories import TenantWithOwner, make_tenant

from autorepair_core import pipelines
from autorepair_core.agent import diagnosis
from autorepair_core.agent.qualify import Category
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import RunEvent
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

DBT_LOGS = "\n".join(
    [
        "12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)",
        '  column "amount_eur" does not exist',
        '  HINT:  Perhaps you meant to reference the column "orders.amount".',
    ]
)


async def open_incident(db: Database, created: TenantWithOwner, logs: str = DBT_LOGS) -> UUID:
    event = RunEvent.model_validate(
        {
            "pipeline": {"external_id": "marts", "orchestrator": "dbt"},
            "run": {"external_id": secrets.token_hex(4)},
            "logs": logs,
        }
    )
    result = await detection.ingest_run(db, created.tenant.id, Actor(type="system"), event)
    assert result.incident_id is not None
    return result.incident_id


async def test_incident_is_qualified_from_its_logs(db: Database) -> None:
    created = await make_tenant(db)
    incident_id = await open_incident(db, created)

    result = await diagnosis.qualify_incident(db, created.tenant.id, incident_id)

    assert result.outcome == "diagnosed" and result.diagnosis is not None
    assert result.diagnosis.category is Category.SCHEMA
    assert result.diagnosis.subcategory == "column_renamed"
    assert result.diagnosis.evidence["suggestion"] == "orders.amount"
    assert result.diagnosis.evidence["dataset"] == "fct_orders"

    [incident] = await detection.list_incidents(db, created.tenant.id, created.owner.id)
    assert (incident.status, incident.category) == ("diagnosed", "schema")
    stored = await diagnosis.latest_diagnosis(db, created.tenant.id, created.owner.id, incident.id)
    assert stored == result.diagnosis

    events = await audit.list_events(db, created.tenant.id, created.owner.id)
    assert events[-1].action == "incident.diagnosed"
    assert events[-1].actor_type == "system"


async def test_replay_is_harmless(db: Database) -> None:
    created = await make_tenant(db)
    incident_id = await open_incident(db, created)
    await diagnosis.qualify_incident(db, created.tenant.id, incident_id)

    again = await diagnosis.qualify_incident(db, created.tenant.id, incident_id)
    assert again.outcome == "already_handled"


async def test_kill_switch_stops_the_agent(db: Database) -> None:
    created = await make_tenant(db)
    incident_id = await open_incident(db, created)
    await pipelines.set_tenant_agent_paused(
        db, created.tenant.id, Actor(type="user", id=created.owner.id), True
    )

    result = await diagnosis.qualify_incident(db, created.tenant.id, incident_id)

    assert result.outcome == "agent_paused"
    [incident] = await detection.list_incidents(db, created.tenant.id, created.owner.id)
    assert incident.status == "open"


async def test_other_tenant_cannot_qualify_the_incident(db: Database) -> None:
    a, b = await make_tenant(db), await make_tenant(db)
    incident_id = await open_incident(db, a)
    result = await diagnosis.qualify_incident(db, b.tenant.id, incident_id)
    assert result.outcome == "not_found"
