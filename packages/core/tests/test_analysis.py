"""Agent analyste de données (docs/SYSTEME_MULTI_AGENT.md, étape 4).

Désactivé : diagnostic identique à avant. Activé, avec un échantillon : il confirme ou met en
doute la cause, sans changer la catégorie ; un doute abaisse la confiance. Jamais bloquant :
sans échantillon il n'est pas consulté, une observation inventée est écartée."""

from typing import Any

from core_factories import TenantWithOwner
from test_assist import OUTLIER_LOGS, SAMPLES, ScriptedLLM, incident, llm_tenant

from autorepair_core import administration
from autorepair_core.administration import Policy
from autorepair_core.agent import diagnosis
from autorepair_core.agent.analysis import DOUBTFUL_CONFIDENCE
from autorepair_core.db import Database
from autorepair_core.llm import profiles
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor


async def qualify(
    db: Database, client: ScriptedLLM, *, enabled: bool = True, samples: bool = True
) -> tuple[TenantWithOwner, diagnosis.Diagnosis]:
    created, gateway = await llm_tenant(db, client)
    actor = Actor(type="user", id=created.owner.id)
    [profile] = await profiles.list_profiles(db, created.tenant.id, created.owner.id)
    await profiles.assign(db, created.tenant.id, actor, "data_analysis", [profile.id])
    if enabled:
        await administration.update_policy(
            db, created.tenant.id, actor, Policy(specialist_agents=["data_analyst"])
        )
    incident_id = await incident(db, created, OUTLIER_LOGS, SAMPLES if samples else None)
    result = await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)
    assert result.diagnosis is not None
    return created, result.diagnosis


async def analyses(db: Database, created: TenantWithOwner) -> list[dict[str, Any]]:
    events = await audit.list_events(db, created.tenant.id, created.owner.id)
    return [e.data for e in events if e.action == "incident.analyzed"]


SEEN = "Le montant « 99999999999.0 » dépasse le type numeric(10, 2)."


async def test_disabled_analyst_changes_nothing(db: Database) -> None:
    client = ScriptedLLM()
    created, found = await qualify(db, client, enabled=False)

    assert client.prompts == [] and "analyse" not in found.evidence
    assert found.method == "rules" and await analyses(db, created) == []


async def test_confirmed_cause_keeps_confidence_and_adds_observations(db: Database) -> None:
    _, reference = await qualify(db, ScriptedLLM(), enabled=False)
    client = ScriptedLLM({"verdict": "confirmed", "observations": [SEEN]})
    created, found = await qualify(db, client)

    assert (found.category, found.confidence) == (reference.category, reference.confidence)
    assert found.evidence["analyse"] == SEEN
    # L'analyste voit l'échantillon masqué : pas d'adresse e-mail en clair.
    assert "99999999999" in client.prompts[0] and "b@x.fr" not in client.prompts[0]
    [event] = await analyses(db, created)
    assert (event["verdict"], event["observations"]) == ("confirmed", [SEEN])


async def test_doubtful_cause_lowers_confidence_but_keeps_category(db: Database) -> None:
    _, reference = await qualify(db, ScriptedLLM(), enabled=False)
    client = ScriptedLLM({"verdict": "doubtful", "observations": [SEEN]})
    _, found = await qualify(db, client)

    assert found.category == reference.category
    assert found.confidence == min(reference.confidence, DOUBTFUL_CONFIDENCE)


async def test_invented_observation_is_dropped(db: Database) -> None:
    _, reference = await qualify(db, ScriptedLLM(), enabled=False)
    invented = "Le montant « 12345678 » apparaît trois fois."
    client = ScriptedLLM({"verdict": "doubtful", "observations": [invented]})
    created, found = await qualify(db, client)

    assert found.confidence == reference.confidence and "analyse" not in found.evidence
    assert await analyses(db, created) == []


async def test_no_sample_no_analysis(db: Database) -> None:
    client = ScriptedLLM()
    created, _ = await qualify(db, client, samples=False)

    assert client.prompts == [] and await analyses(db, created) == []
