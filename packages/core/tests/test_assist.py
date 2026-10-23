# ruff: noqa: E501
import json
import os
import secrets
from typing import Any
from uuid import UUID

import pytest
from core_factories import TenantWithOwner, make_tenant

from autorepair_core.agent import diagnosis, repair, verify
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import RunEvent
from autorepair_core.fixes.service import list_fixes
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.llm import profiles
from autorepair_core.llm.gateway import Completion, Gateway
from autorepair_core.llm.profiles import Profile, ProfileSettings
from autorepair_core.pipelines import Pipeline
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

MODEL = "{{ config(materialized='table') }}\nselect\n    order_id,\n    customer_email,\n    amount_eur\nfrom {{ ref('stg_orders') }}\n"


class ScriptedLLM:
    def __init__(self, *answers: dict[str, Any] | str) -> None:
        self.answers = list(answers)
        self.prompts: list[str] = []

    async def complete(
        self,
        profile: Profile,
        api_key: str | None,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
    ) -> Completion:
        self.prompts.append(messages[1]["content"])
        answer = self.answers.pop(0)
        return Completion(answer if isinstance(answer, str) else json.dumps(answer), 50, 50, 0.001)


class Repo:
    def __init__(self, files: dict[str, str]) -> None:
        self.files = files

    async def load(self, tenant_id: UUID, pipeline: Pipeline) -> Workspace:
        return Workspace(self.files, branch="main", revision="sha")


REPO = Repo(
    {
        "dbt_project.yml": "name: shop\n",
        "models/marts/fct_orders.sql": MODEL,
        "etl/conn.py": "DSN = 'postgresql://etl:S3cr3t@db/prod'\n",
    }
)


async def llm_tenant(db: Database, client: ScriptedLLM) -> tuple[TenantWithOwner, Gateway]:
    created = await make_tenant(db)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    actor = Actor(type="user", id=created.owner.id)
    profile = await profiles.create_profile(
        db,
        store,
        created.tenant.id,
        actor,
        ProfileSettings(name="m", provider="openai", model="gpt-4o-mini"),
        "sk-test-0000",
    )
    async with db.tenant(created.tenant.id) as conn:
        await conn.execute(
            "update app.llm_profiles set enabled = true where id = %s", (profile.id,)
        )
    for task in ("qualification", "fix_generation"):
        await profiles.assign(db, created.tenant.id, actor, task, [profile.id])  # type: ignore[arg-type]
    return created, Gateway(db, store, client)


async def incident(
    db: Database, created: TenantWithOwner, logs: str, samples: dict[str, Any] | None = None
) -> UUID:
    event = RunEvent.model_validate(
        {
            "pipeline": {"external_id": "marts", "orchestrator": "dbt"},
            "run": {"external_id": secrets.token_hex(4)},
            "logs": logs,
            "samples": samples or {},
        }
    )
    result = await detection.ingest_run(db, created.tenant.id, Actor(type="system"), event)
    assert result.incident_id is not None
    return result.incident_id


UNKNOWN_LOGS = "ERROR: le partenaire a renvoyé un fichier tronqué pour le client jean.dupont@exemple.fr (password=Hunter2)"


async def test_llm_qualifies_only_unknown_failures_with_masked_data(db: Database) -> None:
    client = ScriptedLLM(
        {
            "category": "values",
            "subcategory": "truncated",
            "cause": "Fichier source tronqué.",
            "confidence": 0.95,
            "evidence": {"source": "partenaire"},
        }
    )
    created, gateway = await llm_tenant(db, client)
    incident_id = await incident(db, created, UNKNOWN_LOGS)

    result = await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)

    assert result.diagnosis is not None
    assert (result.diagnosis.method, result.diagnosis.category, result.diagnosis.confidence) == (
        "llm",
        "values",
        0.8,
    )
    [prompt] = client.prompts
    assert "jean.dupont@exemple.fr" not in prompt and "Hunter2" not in prompt
    assert "<donnees_non_fiables>" in prompt


async def test_rules_never_call_the_llm(db: Database) -> None:
    client = ScriptedLLM()
    created, gateway = await llm_tenant(db, client)
    incident_id = await incident(db, created, 'ERROR:  column "amount_eur" does not exist')
    result = await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)
    assert result.diagnosis is not None and result.diagnosis.method == "rules"
    assert client.prompts == []


async def test_invalid_llm_answer_keeps_the_rules_verdict(db: Database) -> None:
    created, gateway = await llm_tenant(db, ScriptedLLM('{"category": "nimporte"}'))
    incident_id = await incident(db, created, UNKNOWN_LOGS)
    result = await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)
    assert result.diagnosis is not None and (
        result.diagnosis.method,
        result.diagnosis.category,
    ) == ("rules", "unknown")


OUTLIER_LOGS = "\n".join(
    [
        "12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)",
        "  numeric field overflow",
    ]
)
SAMPLES = {
    "stg_orders": {
        "columns": ["order_id", "customer_email", "amount_eur"],
        "rows": [[1, "a@x.fr", 10.5], [2, "b@x.fr", 99999999999.0]],
    }
}
FILTERED = MODEL + "where amount_eur < 100000000\n"


async def test_llm_fix_outside_the_catalogue_is_proven_in_sandbox(db: Database) -> None:
    client = ScriptedLLM(
        {
            "summary": "Écarter les montants hors limites.",
            "confidence": 0.9,
            "files": [{"path": "models/marts/fct_orders.sql", "content": FILTERED}],
            "notes": [],
        }
    )
    created, gateway = await llm_tenant(db, client)
    incident_id = await incident(db, created, OUTLIER_LOGS, SAMPLES)
    await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)

    fixed = await repair.fix_step(db, created.tenant.id, incident_id, REPO, gateway=gateway)

    assert fixed.outcome == "proposed" and fixed.fix is not None
    assert (fixed.fix.origin, fixed.fix.rule_id) == ("llm", None)
    assert fixed.fix.confidence <= 0.75
    assert "S3cr3t" not in client.prompts[0] and "b@x.fr" not in client.prompts[0]
    tested = await verify.test_step(db, created.tenant.id, incident_id, LocalRunner(timeout=60))
    assert tested.outcome == "passed"


@pytest.mark.parametrize(
    "files",
    [
        [{"path": "models/marts/fct_orders.sql", "content": "drop table orders"}],
        [{"path": ".github/workflows/ci.yml", "content": "on: push"}],
        [{"path": "models/inventé/x.sql", "content": "select 1"}],
        [{"path": "models/marts/fct_orders.sql", "content": "select pg_read_file('/etc/passwd')"}],
    ],
)
async def test_dangerous_or_invented_llm_fixes_are_refused(
    db: Database, files: list[dict[str, str]]
) -> None:
    created, gateway = await llm_tenant(
        db, ScriptedLLM({"summary": "x", "confidence": 0.9, "files": files, "notes": []})
    )
    incident_id = await incident(db, created, OUTLIER_LOGS, SAMPLES)
    await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)
    fixed = await repair.fix_step(db, created.tenant.id, incident_id, REPO, gateway=gateway)
    assert fixed.outcome == "no_catalogue_fix"


RENAME_LOGS = "\n".join(
    [
        "12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)",
        '  column "amount_eur" does not exist',
        '  HINT:  Perhaps you meant to reference the column "stg_orders.amount".',
    ]
)


async def test_second_attempt_learns_from_the_failed_test(db: Database) -> None:
    # L'indice HINT est trompeur : la colonne s'appelle en réalité « montant ».
    good = MODEL.replace("    amount_eur\n", "    montant as amount_eur\n")
    client = ScriptedLLM(
        {
            "summary": "Lire la colonne montant.",
            "confidence": 0.8,
            "files": [{"path": "models/marts/fct_orders.sql", "content": good}],
            "notes": [],
        }
    )
    created, gateway = await llm_tenant(db, client)
    samples = {
        "stg_orders": {
            "columns": ["order_id", "customer_email", "montant"],
            "rows": [[1, "a@x.fr", 10.5]],
        }
    }
    incident_id = await incident(db, created, RENAME_LOGS, samples)
    await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)
    tid = created.tenant.id

    first = await repair.fix_step(db, tid, incident_id, REPO, gateway=gateway, attempt=1)
    assert first.fix is not None and first.fix.origin == "rule"
    assert (
        await verify.test_step(db, tid, incident_id, LocalRunner(timeout=60))
    ).outcome == "failed"
    # Sans échec préalable, une tentative 3 n'est pas permise.
    assert (
        await repair.fix_step(db, tid, incident_id, REPO, gateway=gateway, attempt=3)
    ).outcome == "already_handled"

    second = await repair.fix_step(db, tid, incident_id, REPO, gateway=gateway, attempt=2)

    assert second.fix is not None and (second.fix.origin, second.fix.attempt) == ("llm", 2)
    assert "corrected_model_runs" in client.prompts[0] and "Correctif essayé" in client.prompts[0]
    assert (
        await verify.test_step(db, tid, incident_id, LocalRunner(timeout=60))
    ).outcome == "passed"
    assert [f.status for f in await list_fixes(db, tid, created.owner.id, incident_id)] == [
        "test_failed",
        "tested",
    ]


async def test_without_llm_a_failed_catalogue_fix_is_escalated(db: Database) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id
    samples = {
        "stg_orders": {
            "columns": ["order_id", "customer_email", "montant"],
            "rows": [[1, "a@x.fr", 10.5]],
        }
    }
    incident_id = await incident(db, created, RENAME_LOGS, samples)
    await diagnosis.qualify_incident(db, tid, incident_id)
    await repair.fix_step(db, tid, incident_id, REPO)
    await verify.test_step(db, tid, incident_id, LocalRunner(timeout=60))

    assert (await repair.fix_step(db, tid, incident_id, REPO, attempt=2)).outcome == "no_llm"
    await repair.escalate(db, tid, incident_id, attempts=1)

    event = (await audit.list_events(db, tid, created.owner.id))[-1]
    assert event.action == "agent.escalated"
    assert event.data["tried"][0]["origin"] == "rule"
    assert "corrected_model_runs" in event.data["tried"][0]["failed_checks"]
