# ruff: noqa: E501
"""Déroulé complet de l'agent jusqu'à la Pull Request, partagé par les tests."""

import secrets
from uuid import UUID

from core_factories import TenantWithOwner, make_tenant

from autorepair_core import pipelines
from autorepair_core.agent import diagnosis, repair, submit, verify
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import IngestResult, RunEvent
from autorepair_core.git import connections
from autorepair_core.git.connections import GitHubWorkspaces
from autorepair_core.git.github import GitHubApp
from autorepair_core.git.hosting import GitHosting
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.tenancy.models import Actor

SECRET = "secret-de-signature-des-retours"
MODEL = "{{ config(materialized='table') }}\nselect\n    order_id,\n    amount_eur\nfrom {{ ref('stg_orders') }}\n"
LOGS = "\n".join(
    [
        "12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)",
        '  column "amount_eur" does not exist',
        '  HINT:  Perhaps you meant to reference the column "stg_orders.amount".',
    ]
)
SAMPLES = {"stg_orders": {"columns": ["order_id", "amount"], "rows": [[1, 10.5], [2, 7.0]]}}


async def run(db: Database, tenant_id: UUID, *, failed: bool = True) -> IngestResult:
    payload: dict[str, object] = {
        "pipeline": {"external_id": "marts", "orchestrator": "dbt"},
        "run": {"external_id": secrets.token_hex(4), "status": "failed" if failed else "succeeded"},
    }
    if failed:
        payload |= {"logs": LOGS, "samples": SAMPLES}
    return await detection.ingest_run(
        db, tenant_id, Actor(type="system"), RunEvent.model_validate(payload)
    )


async def tested_fix(db: Database, github: GitHubApp) -> tuple[TenantWithOwner, UUID]:
    """Tenant connecté à GitHub, dont un incident a un correctif prouvé en sandbox."""
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    await connections.connect_installation(
        db,
        github,
        signing_secret=SECRET,
        user_id=owner,
        state=connections.sign_state(SECRET, tid, owner),
        installation_id=42,
        code="bon-code",
    )
    await pipelines.create_pipeline(
        db,
        tid,
        Actor(type="user", id=owner),
        name="Marts",
        orchestrator="dbt",
        external_id="marts",
        repository="acme/shop",
    )
    incident_id = (await run(db, tid)).incident_id
    assert incident_id is not None
    await diagnosis.qualify_incident(db, tid, incident_id)
    await repair.fix_step(db, tid, incident_id, GitHubWorkspaces(db, github))
    await verify.test_step(db, tid, incident_id, LocalRunner(timeout=60))
    return created, incident_id


async def submitted_fix(db: Database, github: GitHubApp) -> tuple[TenantWithOwner, UUID]:
    """Tenant connecté à GitHub, dont un incident a une Pull Request ouverte."""
    created, incident_id = await tested_fix(db, github)
    tid = created.tenant.id
    result = await submit.submit_step(db, tid, incident_id, GitHosting(db, github))
    assert result.outcome == "submitted"
    return created, incident_id
