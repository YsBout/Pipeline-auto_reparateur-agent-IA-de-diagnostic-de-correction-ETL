import secrets

import psycopg
from core_factories import make_tenant

from autorepair_core.db import Database
from autorepair_core.detection import service
from autorepair_core.detection.models import MAX_LOGS_LENGTH, RunEvent
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

ACTOR = Actor(type="system")


def failed_run(
    run_id: str | None = None,
    message: str = 'invalid input syntax for type date: "23/10/2026"',
    **extra: object,
) -> RunEvent:
    return RunEvent.model_validate(
        {
            "pipeline": {"external_id": "orders_daily", "name": "Commandes"},
            "run": {"external_id": run_id or secrets.token_hex(4), "task_id": "load"},
            "error": {"type": "PostgresError", "message": message},
            **extra,
        }
    )


async def test_failed_run_opens_incident_and_registers_pipeline(db: Database) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id

    result = await service.ingest_run(db, tid, ACTOR, failed_run())

    assert result.incident_created and not result.duplicate_run
    [incident] = await service.list_incidents(db, tid, created.owner.id)
    assert incident.id == result.incident_id
    assert incident.status == "open"
    assert incident.error_type == "PostgresError"
    assert incident.task_id == "load"
    actions = [e.action for e in await audit.list_events(db, tid, created.owner.id)]
    assert actions[-2:] == ["pipeline.registered", "incident.opened"]


async def test_repeated_failures_are_deduplicated(db: Database) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id

    first = await service.ingest_run(db, tid, ACTOR, failed_run())
    second = await service.ingest_run(
        db, tid, ACTOR, failed_run(message='invalid input syntax for type date: "24/10/2026"')
    )
    other = await service.ingest_run(db, tid, ACTOR, failed_run(message="division by zero"))

    assert second.incident_id == first.incident_id and not second.incident_created
    assert other.incident_id != first.incident_id and other.incident_created
    by_id = {i.id: i for i in await service.list_incidents(db, tid, created.owner.id)}
    assert first.incident_id is not None
    assert by_id[first.incident_id].occurrences == 2


async def test_resent_run_is_idempotent(db: Database) -> None:
    created = await make_tenant(db)
    event = failed_run("run-42")
    first = await service.ingest_run(db, created.tenant.id, ACTOR, event)
    again = await service.ingest_run(db, created.tenant.id, ACTOR, event)

    assert again.duplicate_run and not again.incident_created
    assert (again.run_id, again.incident_id) == (first.run_id, first.incident_id)
    [incident] = await service.list_incidents(db, created.tenant.id, created.owner.id)
    assert incident.occurrences == 1


async def test_resolved_incident_is_not_reused(db: Database, admin_url: str) -> None:
    created = await make_tenant(db)
    first = await service.ingest_run(db, created.tenant.id, ACTOR, failed_run())
    with psycopg.connect(admin_url) as conn:
        conn.execute(
            "update app.incidents set status = 'resolved' where id = %s", (first.incident_id,)
        )

    again = await service.ingest_run(db, created.tenant.id, ACTOR, failed_run())
    assert again.incident_created and again.incident_id != first.incident_id


async def test_successful_run_opens_nothing(db: Database) -> None:
    created = await make_tenant(db)
    event = RunEvent.model_validate(
        {"pipeline": {"external_id": "p"}, "run": {"external_id": "r1", "status": "succeeded"}}
    )
    result = await service.ingest_run(db, created.tenant.id, ACTOR, event)
    assert result.incident_id is None
    assert await service.list_incidents(db, created.tenant.id, created.owner.id) == []


async def test_logs_are_bounded_and_parsed(db: Database, admin_url: str) -> None:
    created = await make_tenant(db)
    logs = (
        "x" * (MAX_LOGS_LENGTH + 10)
        + "\nTraceback (most recent call last):\n  File \"a.py\", line 1\nKeyError: 'client_id'\n"
    )
    event = RunEvent.model_validate(
        {"pipeline": {"external_id": "p"}, "run": {"external_id": "r1"}, "logs": logs}
    )
    result = await service.ingest_run(db, created.tenant.id, ACTOR, event)

    [incident] = await service.list_incidents(db, created.tenant.id, created.owner.id)
    assert (incident.error_type, incident.error_message) == ("KeyError", "'client_id'")
    with psycopg.connect(admin_url) as conn:
        row = conn.execute(
            "select length(logs), logs_truncated from app.runs where id = %s", (result.run_id,)
        ).fetchone()
    assert row == (MAX_LOGS_LENGTH, True)


async def test_incidents_are_isolated_per_tenant(db: Database) -> None:
    a, b = await make_tenant(db), await make_tenant(db)
    await service.ingest_run(db, a.tenant.id, ACTOR, failed_run())
    assert await service.list_incidents(db, b.tenant.id, b.owner.id) == []
