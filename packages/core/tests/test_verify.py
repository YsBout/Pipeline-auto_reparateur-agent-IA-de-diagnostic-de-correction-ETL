import secrets
from uuid import UUID

import pytest
from core_factories import TenantWithOwner, make_tenant
from pydantic import ValidationError

from autorepair_core.agent import diagnosis, repair, verify
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import RunEvent
from autorepair_core.fixes.service import list_fixes
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.pipelines import Pipeline
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

MODEL = "select\n    order_id,\n    amount_eur\nfrom {{ ref('stg_orders') }}\n"
LOGS = "\n".join(
    [
        "12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)",
        '  column "amount_eur" does not exist',
        '  HINT:  Perhaps you meant to reference the column "stg_orders.amount".',
    ]
)


class Repo:
    async def load(self, tenant_id: UUID, pipeline: Pipeline) -> Workspace:
        return Workspace({"dbt_project.yml": "name: shop\n", "models/marts/fct_orders.sql": MODEL})


async def fixed_incident(
    db: Database, created: TenantWithOwner, *, samples: dict[str, object] | None = None
) -> UUID:
    event = RunEvent.model_validate(
        {
            "pipeline": {"external_id": "marts", "orchestrator": "dbt"},
            "run": {"external_id": secrets.token_hex(4)},
            "logs": LOGS,
            "samples": samples or {},
        }
    )
    result = await detection.ingest_run(db, created.tenant.id, Actor(type="system"), event)
    assert result.incident_id is not None
    await diagnosis.qualify_incident(db, created.tenant.id, result.incident_id)
    fixed = await repair.fix_step(db, created.tenant.id, result.incident_id, Repo())
    assert fixed.outcome == "proposed"
    return result.incident_id


async def test_fix_is_proven_in_sandbox(db: Database) -> None:
    created = await make_tenant(db)
    incident_id = await fixed_incident(
        db,
        created,
        samples={"stg_orders": {"columns": ["order_id", "amount"], "rows": [[1, 10.5], [2, 7.0]]}},
    )

    result = await verify.test_step(db, created.tenant.id, incident_id, LocalRunner(timeout=60))

    assert result.outcome == "passed" and result.report is not None
    assert result.report.runner == "local"
    checks = {c["name"]: c["passed"] for c in result.report.checks}
    assert checks["reproduction"] is True and checks["corrected_model_runs"] is True
    [fix] = await list_fixes(db, created.tenant.id, created.owner.id, incident_id)
    assert fix.status == "tested"
    stored = await verify.latest_report(db, created.tenant.id, created.owner.id, fix.id)
    assert stored == result.report
    events = await audit.list_events(db, created.tenant.id, created.owner.id)
    assert (events[-1].action, events[-1].data["passed"]) == ("fix.tested", True)

    again = await verify.test_step(db, created.tenant.id, incident_id, LocalRunner(timeout=60))
    assert again.outcome == "already_handled"


async def test_wrong_fix_fails_and_is_never_marked_tested(db: Database) -> None:
    created = await make_tenant(db)
    # L'échantillon montre que la colonne s'appelle désormais « montant », pas « amount » :
    # le correctif proposé (indice HINT trompeur) échoue en sandbox.
    incident_id = await fixed_incident(
        db,
        created,
        samples={"stg_orders": {"columns": ["order_id", "montant"], "rows": [[1, 10.5]]}},
    )

    result = await verify.test_step(db, created.tenant.id, incident_id, LocalRunner(timeout=60))

    assert result.outcome == "failed"
    [fix] = await list_fixes(db, created.tenant.id, created.owner.id, incident_id)
    assert fix.status == "test_failed"


async def test_without_sample_the_fix_is_untestable(db: Database) -> None:
    created = await make_tenant(db)
    incident_id = await fixed_incident(db, created)

    result = await verify.test_step(db, created.tenant.id, incident_id, LocalRunner(timeout=60))

    assert result.outcome == "unsupported"
    assert result.report is not None and "échantillon" in (result.report.error or "")
    [fix] = await list_fixes(db, created.tenant.id, created.owner.id, incident_id)
    assert fix.status == "proposed"


async def test_samples_are_bounded_at_ingestion() -> None:
    rows = [[1]] * 60_000
    with pytest.raises(ValidationError, match="100000"):
        RunEvent.model_validate(
            {
                "pipeline": {"external_id": "p"},
                "run": {"external_id": "r"},
                "samples": {
                    "a": {"columns": ["x"], "rows": rows},
                    "b": {"columns": ["x"], "rows": rows},
                },
            }
        )
