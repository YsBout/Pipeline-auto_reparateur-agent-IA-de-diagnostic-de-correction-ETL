"""Agent relecteur (docs/SYSTEME_MULTI_AGENT.md, étape 2).

Désactivé : l'étape « Corriger » est identique à avant. Activé : il approuve, ou renvoie le
correctif une fois au correcteur avec des remarques citant le correctif. Jamais bloquant : sans
modèle, avec une remarque inventée ou une reprise en échec, le premier correctif poursuit."""

from typing import Any
from uuid import UUID

from core_factories import TenantWithOwner
from test_assist import FILTERED, OUTLIER_LOGS, REPO, SAMPLES, ScriptedLLM, incident, llm_tenant

from autorepair_core import administration
from autorepair_core.administration import Policy
from autorepair_core.agent import diagnosis, repair, verify
from autorepair_core.db import Database
from autorepair_core.llm import profiles
from autorepair_core.llm.gateway import Gateway
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

PATH = "models/marts/fct_orders.sql"
STRICTER = FILTERED.replace("< 100000000", "between 0 and 99999999")


def fix(content: str) -> dict[str, Any]:
    return {
        "summary": "Écarter les montants hors limites.",
        "confidence": 0.9,
        "files": [{"path": PATH, "content": content}],
        "notes": [],
    }


async def tenant(
    db: Database, client: ScriptedLLM, *, enabled: bool = True, assigned: bool = True
) -> tuple[TenantWithOwner, Gateway, UUID]:
    created, gateway = await llm_tenant(db, client)
    actor = Actor(type="user", id=created.owner.id)
    if assigned:
        [profile] = await profiles.list_profiles(db, created.tenant.id, created.owner.id)
        await profiles.assign(db, created.tenant.id, actor, "review", [profile.id])
    if enabled:
        await administration.update_policy(
            db, created.tenant.id, actor, Policy(specialist_agents=["reviewer"])
        )
    incident_id = await incident(db, created, OUTLIER_LOGS, SAMPLES)
    await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)
    return created, gateway, incident_id


async def reviews(db: Database, created: TenantWithOwner) -> list[dict[str, Any]]:
    events = await audit.list_events(db, created.tenant.id, created.owner.id)
    return [e.data for e in events if e.action == "fix.reviewed"]


async def run(db: Database, created: TenantWithOwner, gateway: Gateway, incident_id: UUID) -> str:
    """Diff du correctif proposé par l'étape « Corriger »."""
    fixed = await repair.fix_step(db, created.tenant.id, incident_id, REPO, gateway=gateway)
    assert fixed.outcome == "proposed" and fixed.fix is not None
    assert (fixed.fix.origin, fixed.fix.rule_id) == ("llm", None)
    return fixed.fix.diff


async def test_disabled_reviewer_changes_nothing(db: Database) -> None:
    client = ScriptedLLM(fix(FILTERED))
    created, gateway, incident_id = await tenant(db, client, enabled=False)

    diff = await run(db, created, gateway, incident_id)

    assert "where amount_eur < 100000000" in diff
    assert len(client.prompts) == 1 and await reviews(db, created) == []


async def test_approved_fix_goes_on_to_the_sandbox(db: Database) -> None:
    client = ScriptedLLM(fix(FILTERED), {"verdict": "approve", "remarks": []})
    created, gateway, incident_id = await tenant(db, client)

    diff = await run(db, created, gateway, incident_id)

    assert "where amount_eur < 100000000" in diff and len(client.prompts) == 2
    # Le relecteur reçoit le diff, jamais l'échantillon de données.
    assert "amount_eur < 100000000" in client.prompts[1] and "a@x.fr" not in client.prompts[1]
    assert await reviews(db, created) == [
        {"attempt": 1, "verdict": "approve", "remarks": [], "revised": False}
    ]
    tested = await verify.test_step(db, created.tenant.id, incident_id, LocalRunner(timeout=60))
    assert tested.outcome == "passed"


async def test_revision_is_asked_once_with_the_remarks(db: Database) -> None:
    remark = "La borne « amount_eur < 100000000 » laisse passer les montants négatifs."
    client = ScriptedLLM(fix(FILTERED), {"verdict": "revise", "remarks": [remark]}, fix(STRICTER))
    created, gateway, incident_id = await tenant(db, client)

    diff = await run(db, created, gateway, incident_id)

    assert "between 0 and 99999999" in diff and len(client.prompts) == 3
    assert f"Relecteur : {remark}" in client.prompts[2]
    [review] = await reviews(db, created)
    assert (review["verdict"], review["remarks"], review["revised"]) == ("revise", [remark], True)


async def test_failed_revision_keeps_the_first_fix(db: Database) -> None:
    remark = "La borne « amount_eur < 100000000 » laisse passer les montants négatifs."
    client = ScriptedLLM(fix(FILTERED), {"verdict": "revise", "remarks": [remark]}, "pas du json")
    created, gateway, incident_id = await tenant(db, client)

    diff = await run(db, created, gateway, incident_id)

    assert "where amount_eur < 100000000" in diff
    [review] = await reviews(db, created)
    assert review["revised"] is False


async def test_invented_remark_is_ignored(db: Database) -> None:
    client = ScriptedLLM(
        fix(FILTERED),
        {"verdict": "revise", "remarks": ["Retirer « drop table customers » du correctif."]},
    )
    created, gateway, incident_id = await tenant(db, client)

    diff = await run(db, created, gateway, incident_id)

    assert "where amount_eur < 100000000" in diff and len(client.prompts) == 2
    assert await reviews(db, created) == []


async def test_reviewer_without_model_never_blocks(db: Database) -> None:
    client = ScriptedLLM(fix(FILTERED))
    created, gateway, incident_id = await tenant(db, client, assigned=False)

    diff = await run(db, created, gateway, incident_id)

    assert "where amount_eur < 100000000" in diff and len(client.prompts) == 1
    assert await reviews(db, created) == []
