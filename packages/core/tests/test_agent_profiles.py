"""Profils d'agent par pipeline (docs/SYSTEME_MULTI_AGENT.md, étape 5).

Un pipeline sans profil suit la politique du tenant, comme avant. Avec un profil, son moteur et
ses agents spécialisés remplacent ceux du tenant pour ce pipeline seulement ; le reste de la
politique (seuils, budgets…) reste celui du tenant."""

import pytest
from core_factories import make_tenant
from test_assist import OUTLIER_LOGS, REPO, SAMPLES, incident, llm_tenant
from test_category_fixers import FIX, RecordingLLM

from autorepair_core import administration, agent_profiles, pipelines
from autorepair_core.administration import Policy
from autorepair_core.agent import diagnosis, repair
from autorepair_core.agent.category_fixers import CATEGORY_FIXERS
from autorepair_core.agent_profiles import AgentProfileSettings, policy_for_pipeline
from autorepair_core.db import Database
from autorepair_core.tenancy.models import Actor


async def test_profiles_are_named_listed_and_deleted(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    pipeline = await pipelines.create_pipeline(
        db, tid, actor, name="Ventes", orchestrator="dbt", external_id="ventes"
    )
    critical = await agent_profiles.create_agent_profile(
        db, tid, actor,
        AgentProfileSettings(name="Critique", agent_engine="llm", specialist_agents=["reviewer"]),
    )  # fmt: skip
    with pytest.raises(agent_profiles.AgentProfileNameTakenError):
        await agent_profiles.create_agent_profile(
            db, tid, actor, AgentProfileSettings(name="Critique")
        )

    await agent_profiles.assign_agent_profile(db, tid, actor, pipeline.id, critical.id)
    [listed] = await agent_profiles.list_agent_profiles(db, tid, created.owner.id)
    assert listed.pipeline_ids == [pipeline.id]
    [reloaded] = await pipelines.list_pipelines(db, tid, created.owner.id)
    assert reloaded.agent_profile_id == critical.id

    updated = await agent_profiles.update_agent_profile(
        db, tid, actor, critical.id,
        AgentProfileSettings(name="Critique", specialist_agents=["reviewer", "data_analyst"]),
    )  # fmt: skip
    assert updated.agent_engine == "state_graph"
    assert updated.specialist_agents == ["data_analyst", "reviewer"]

    # Supprimé : le pipeline revient aux réglages du tenant.
    await agent_profiles.delete_agent_profile(db, tid, actor, critical.id)
    [reloaded] = await pipelines.list_pipelines(db, tid, created.owner.id)
    assert reloaded.agent_profile_id is None


async def test_profile_overrides_engine_and_specialists_only(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    await administration.update_policy(db, tid, actor, Policy(min_fix_confidence=0.7))
    followed = await pipelines.create_pipeline(
        db, tid, actor, name="Ventes", orchestrator="dbt", external_id="ventes"
    )
    other = await pipelines.create_pipeline(
        db, tid, actor, name="Stocks", orchestrator="dbt", external_id="stocks"
    )
    profile = await agent_profiles.create_agent_profile(
        db, tid, actor,
        AgentProfileSettings(name="LLM", agent_engine="llm", specialist_agents=["reviewer"]),
    )  # fmt: skip
    await agent_profiles.assign_agent_profile(db, tid, actor, followed.id, profile.id)

    async with db.tenant(tid) as conn:
        mine = await policy_for_pipeline(conn, followed.id)
        theirs = await policy_for_pipeline(conn, other.id)
    assert (mine.agent_engine, mine.specialist_agents) == ("llm", ["reviewer"])
    assert mine.min_fix_confidence == 0.7
    assert theirs == await administration.get_policy(db, tid, created.owner.id)


async def test_an_incident_follows_the_profile_of_its_pipeline(db: Database) -> None:
    client = RecordingLLM(FIX)
    created, gateway = await llm_tenant(db, client)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    incident_id = await incident(db, created, OUTLIER_LOGS, SAMPLES)
    [pipeline] = await pipelines.list_pipelines(db, tid, created.owner.id)
    profile = await agent_profiles.create_agent_profile(
        db,
        tid,
        actor,
        AgentProfileSettings(name="Spécialistes", specialist_agents=["category_fixers"]),
    )
    await agent_profiles.assign_agent_profile(db, tid, actor, pipeline.id, profile.id)

    await diagnosis.qualify_incident(db, tid, incident_id, gateway=gateway)
    fixed = await repair.fix_step(db, tid, incident_id, REPO, gateway=gateway)

    # Le tenant n'active aucun agent ; le profil du pipeline active les correcteurs par catégorie.
    assert (await administration.get_policy(db, tid, created.owner.id)).specialist_agents == []
    assert fixed.fix is not None and fixed.fix.parameters["specialist"] == "values"
    assert CATEGORY_FIXERS["values"].method in client.instructions[0]
