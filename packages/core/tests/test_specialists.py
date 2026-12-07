"""Contrat commun des agents spécialisés (docs/SYSTEME_MULTI_AGENT.md, étape 1).

Désactivé par défaut, sans effet tant qu'il n'est pas activé, et jamais bloquant : un agent sans
profil ou en panne renvoie None avec son motif, et le coordinateur continue comme avant."""

import json
import os

import psycopg
import pytest
from core_factories import make_tenant
from pydantic import BaseModel, ValidationError
from test_llm import FakeClient, make_profile, payload

from autorepair_core import administration
from autorepair_core.administration import Policy
from autorepair_core.agent.specialists import SPECIALISTS, consult, enabled
from autorepair_core.db import Database
from autorepair_core.llm import profiles
from autorepair_core.llm.gateway import Gateway
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy.models import Actor


class Review(BaseModel):
    verdict: str


@pytest.fixture
def store(db: Database) -> SecretStore:
    return SecretStore(db, LocalKeyProvider(os.urandom(32)))


async def test_no_specialist_by_default_and_policy_round_trip(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    policy = await administration.get_policy(db, tid, created.owner.id)
    assert policy.specialist_agents == []
    assert not any(enabled(policy, key) for key in SPECIALISTS)

    updated = await administration.update_policy(
        db, tid, actor, Policy(specialist_agents=["reviewer", "reviewer", "category_fixers"])
    )
    assert updated.specialist_agents == ["category_fixers", "reviewer"]
    assert enabled(updated, "reviewer") and not enabled(updated, "data_analyst")
    with pytest.raises(ValidationError):
        Policy(specialist_agents=["inconnu"])  # type: ignore[list-item]


async def test_database_refuses_an_unknown_specialist(db: Database, admin_url: str) -> None:
    created = await make_tenant(db)
    await administration.update_policy(
        db, created.tenant.id, Actor(type="user", id=created.owner.id), Policy()
    )
    with psycopg.connect(admin_url) as conn, pytest.raises(psycopg.errors.CheckViolation):
        conn.execute(
            "update app.tenant_policies set specialist_agents = '{inconnu}' where tenant_id = %s",
            (created.tenant.id,),
        )


async def test_disabled_specialist_never_calls_the_model(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    profile = await make_profile(db, store, created, "relecteur")
    await profiles.assign(db, tid, actor, "review", [profile.id])
    client = FakeClient(json.dumps({"verdict": "ok"}))
    trace: list[str] = []

    result = await consult(
        Gateway(db, store, client), Policy(), "reviewer", tid,
        instructions="Relis.", payload=payload, schema=Review, trace=trace,
    )  # fmt: skip

    assert result is None and client.calls == [] and trace == []


async def test_enabled_specialist_answers_with_its_own_task(
    db: Database, store: SecretStore
) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    profile = await make_profile(db, store, created, "relecteur")
    await profiles.assign(db, tid, actor, "review", [profile.id])
    client = FakeClient(json.dumps({"verdict": "à reprendre"}))

    result = await consult(
        Gateway(db, store, client), Policy(specialist_agents=["reviewer"]), "reviewer", tid,
        instructions="Relis.", payload=payload, schema=Review,
    )  # fmt: skip

    assert result is not None and result.value.verdict == "à reprendre"
    assert [c["profile"] for c in client.calls] == ["relecteur"]


async def test_enabled_specialist_without_model_or_answer_falls_back(
    db: Database, store: SecretStore
) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    policy = Policy(specialist_agents=["reviewer"])

    # Plateforme sans passerelle LLM.
    trace: list[str] = []
    none = await consult(
        None, policy, "reviewer", tid, instructions="Relis.", payload=payload, schema=Review,
        trace=trace,
    )  # fmt: skip
    assert none is None and trace == ["relecteur : aucun modèle LLM configuré sur la plateforme"]

    # Aucun profil affecté à la tâche « review ».
    trace = []
    client = FakeClient()
    gateway = Gateway(db, store, client)
    unassigned = await consult(
        gateway, policy, "reviewer", tid, instructions="Relis.", payload=payload, schema=Review,
        trace=trace,
    )  # fmt: skip
    assert unassigned is None and client.calls == []
    assert len(trace) == 1 and trace[0].startswith("relecteur : ")

    # Réponse hors format : rejetée, motif rapporté.
    profile = await make_profile(db, store, created, "relecteur")
    await profiles.assign(db, tid, actor, "review", [profile.id])
    client.answers.append("pas du json")
    trace = []
    invalid = await consult(
        gateway, policy, "reviewer", tid, instructions="Relis.", payload=payload, schema=Review,
        trace=trace,
    )  # fmt: skip
    assert invalid is None and "format JSON attendu" in trace[0]


async def test_new_tasks_accept_assignments(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    profile = await make_profile(db, store, created, "analyste")
    for task in ("review", "data_analysis"):
        await profiles.assign(db, tid, actor, task, [profile.id])
