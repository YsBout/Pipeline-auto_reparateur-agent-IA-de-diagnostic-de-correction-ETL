"""Profils d'agent par pipeline (docs/SYSTEME_MULTI_AGENT.md, étape 5).

Un pipeline sans profil suit la politique du tenant, comme avant. Avec un profil, son moteur et
ses agents spécialisés remplacent ceux du tenant pour ce pipeline seulement ; le reste de la
politique (seuils, budgets…) reste celui du tenant."""

from typing import Any
from uuid import UUID, uuid4

import pytest
from core_factories import make_tenant
from pydantic import ValidationError
from test_assist import OUTLIER_LOGS, REPO, SAMPLES, incident, llm_tenant
from test_category_fixers import FIX, RecordingLLM

from autorepair_core import administration, agent_profiles, pipelines
from autorepair_core.administration import Policy
from autorepair_core.agent import diagnosis, repair
from autorepair_core.agent.category_fixers import CATEGORY_FIXERS
from autorepair_core.agent_profiles import AgentProfileSettings, policy_for_pipeline
from autorepair_core.db import Database
from autorepair_core.llm import profiles
from autorepair_core.llm.profiles import Profile, ProfileSettings
from autorepair_core.secrets import SecretStore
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


class NamedLLM(RecordingLLM):
    """Garde aussi le nom du profil LLM qui a répondu."""

    def __init__(self, *answers: Any) -> None:
        super().__init__(*answers)
        self.profiles: list[str] = []

    async def complete(
        self, profile: Profile, api_key: str | None, messages: Any, schema: Any
    ) -> Any:
        self.profiles.append(profile.name)
        return await super().complete(profile, api_key, messages, schema)


async def strong_profile(
    db: Database, store: SecretStore, tenant_id: UUID, owner_id: UUID, name: str = "fort"
) -> UUID:
    created = await profiles.create_profile(
        db, store, tenant_id, Actor(type="user", id=owner_id),
        ProfileSettings(name=name, provider="openai", model="gpt-4o"), "sk-test-fort",
    )  # fmt: skip
    async with db.tenant(tenant_id) as conn:
        await conn.execute(
            "update app.llm_profiles set enabled = true where id = %s", (created.id,)
        )
    return created.id


async def test_profile_models_come_first_with_the_tenant_chain_behind(db: Database) -> None:
    created, gateway = await llm_tenant(db, NamedLLM())
    store = gateway._secrets
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    [tenant_model] = await profiles.list_profiles(db, tid, created.owner.id)
    strong = await strong_profile(db, store, tid, created.owner.id)
    profile = await agent_profiles.create_agent_profile(
        db, tid, actor, AgentProfileSettings(name="Fort", models={"fix_generation": [strong]})
    )
    assert profile.models == {"fix_generation": [strong]}

    async with db.tenant(tid) as conn:
        chosen = [p.id for p in await profiles.chain_for(conn, "fix_generation", profile.id)]
        untouched = [p.id for p in await profiles.chain_for(conn, "qualification", profile.id)]
        tenant = [p.id for p in await profiles.chain_for(conn, "fix_generation")]
    assert chosen == [strong, tenant_model.id]
    assert untouched == [tenant_model.id] and tenant == [tenant_model.id]

    # Supprimer le profil LLM le retire des modèles du profil d'agent.
    await profiles.delete_profile(db, store, tid, actor, strong)
    [reloaded] = await agent_profiles.list_agent_profiles(db, tid, created.owner.id)
    assert reloaded.models == {}


async def test_embeddings_and_unknown_models_are_refused(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    with pytest.raises(ValidationError):
        AgentProfileSettings(name="X", models={"embeddings": []})  # type: ignore[dict-item]
    with pytest.raises(profiles.ProfileError):
        await agent_profiles.create_agent_profile(
            db, tid, actor, AgentProfileSettings(name="X", models={"review": [uuid4()]})
        )
    assert await agent_profiles.list_agent_profiles(db, tid, created.owner.id) == []


async def test_an_incident_uses_the_models_of_its_pipeline_profile(db: Database) -> None:
    client = NamedLLM(FIX)
    created, gateway = await llm_tenant(db, client)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    incident_id = await incident(db, created, OUTLIER_LOGS, SAMPLES)
    [pipeline] = await pipelines.list_pipelines(db, tid, created.owner.id)
    strong = await strong_profile(db, gateway._secrets, tid, created.owner.id)
    profile = await agent_profiles.create_agent_profile(
        db, tid, actor, AgentProfileSettings(name="Fort", models={"fix_generation": [strong]})
    )
    await agent_profiles.assign_agent_profile(db, tid, actor, pipeline.id, profile.id)

    await diagnosis.qualify_incident(db, tid, incident_id, gateway=gateway)
    fixed = await repair.fix_step(db, tid, incident_id, REPO, gateway=gateway)

    assert fixed.fix is not None and client.profiles == ["fort"]
