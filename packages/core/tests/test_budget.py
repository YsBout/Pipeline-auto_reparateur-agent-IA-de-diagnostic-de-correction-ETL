"""Budget de l'agent par incident : plafond de jetons, durée maximale, escalade motivée."""

from uuid import UUID

import psycopg
from core_factories import make_tenant
from pydantic import BaseModel
from test_assist import REPO, UNKNOWN_LOGS, ScriptedLLM, incident, llm_tenant

from autorepair_core import administration
from autorepair_core.administration import Policy
from autorepair_core.agent import diagnosis, repair
from autorepair_core.agent.budget import incident_budget
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

RENAME = 'ERROR:  column "amount_eur" does not exist'


async def spend(db: Database, tenant_id: UUID, incident_id: UUID, tokens: int) -> None:
    async with db.tenant(tenant_id) as conn:
        await conn.execute(
            "insert into app.llm_calls (tenant_id, task, incident_id, status, prompt_tokens, "
            "completion_tokens) "
            "values (app.current_tenant_id(), 'fix_generation', %s, 'ok', %s, 0)",
            (incident_id, tokens),
        )


async def test_token_ceiling_stops_the_agent_and_escalates_with_the_reason(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    incident_id = await incident(db, created, RENAME)
    await diagnosis.qualify_incident(db, tid, incident_id)
    await spend(db, tid, incident_id, 199_999)
    async with db.tenant(tid) as conn:
        assert (await incident_budget(conn, incident_id)).exhausted is None

    await spend(db, tid, incident_id, 1)

    assert (await repair.fix_step(db, tid, incident_id, REPO)).outcome == "budget_exhausted"
    assert await repair.escalate(db, tid, incident_id, attempts=0) == "tokens"
    async with db.tenant(tid) as conn:
        found = await detection.get_incident(conn, incident_id)
    assert found is not None
    assert found.escalated_at is not None and found.escalation_reason == "tokens"
    event = (await audit.list_events(db, tid, owner))[-1]
    assert (event.action, event.data["reason"]) == ("agent.escalated", "tokens")


async def test_without_ceiling_only_the_duration_counts(db: Database, admin_url: str) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id
    actor = Actor(type="user", id=created.owner.id)
    await administration.update_policy(
        db, tid, actor, Policy(incident_token_budget=None, incident_max_minutes=10)
    )
    incident_id = await incident(db, created, RENAME)
    await diagnosis.qualify_incident(db, tid, incident_id)
    await spend(db, tid, incident_id, 5_000_000)
    async with db.tenant(tid) as conn:
        assert (await incident_budget(conn, incident_id)).exhausted is None

    # Le travail de l'agent a commencé il y a 11 minutes ; une reprise ne remet pas l'horloge.
    with psycopg.connect(admin_url) as conn:
        conn.execute(
            "update app.incidents set agent_started_at = now() - interval '11 minutes' "
            "where id = %s",
            (incident_id,),
        )
    await diagnosis.qualify_incident(db, tid, incident_id)

    async with db.tenant(tid) as conn:
        budget = await incident_budget(conn, incident_id)
    assert budget.exhausted == "duration" and budget.elapsed_minutes >= 11
    assert await repair.escalate(db, tid, incident_id, attempts=1) == "duration"
    # Un motif explicite prévaut.
    assert await repair.escalate(db, tid, incident_id, attempts=3, reason="attempts") == "attempts"


class Answer(BaseModel):
    text: str


async def test_gateway_makes_no_call_once_the_budget_is_spent(db: Database) -> None:
    client = ScriptedLLM({"text": "ok"})
    created, gateway = await llm_tenant(db, client)
    tid = created.tenant.id
    incident_id = await incident(db, created, UNKNOWN_LOGS)
    await spend(db, tid, incident_id, 200_000)

    result = await gateway.structured(
        tid,
        "fix_generation",
        instructions="Réponds.",
        payload=lambda level: {"question": "?"},
        schema=Answer,
        incident_id=incident_id,
    )

    assert result is None and client.prompts == []
