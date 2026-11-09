# ruff: noqa: E501
import json
import os
import secrets
from typing import Any
from uuid import UUID

import pytest
from core_factories import TenantWithOwner, make_tenant

from autorepair_core import administration
from autorepair_core.administration import Policy
from autorepair_core.agent import assist, diagnosis, repair, verify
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
    # Le motif du refus est donné : « aucun correctif connu » seul ne disait rien.
    assert fixed.detail is not None and fixed.detail.startswith("LLM : ")
    assert "contrôle statique" in fixed.detail or "absent du dépôt" in fixed.detail


class FailingLLM(ScriptedLLM):
    async def complete(
        self,
        profile: Profile,
        api_key: str | None,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
    ) -> Completion:
        raise ConnectionError("Connection refused")


@pytest.mark.parametrize(
    ("client", "reason"),
    [
        (FailingLLM(), "appel en échec, ConnectionError : Connection refused"),
        (ScriptedLLM("je ne sais pas"), "hors du format JSON attendu"),
        (
            ScriptedLLM({"summary": "x", "confidence": 0.9, "files": [], "notes": []}),
            "sans proposer",
        ),
    ],
)
async def test_why_the_model_gave_no_fix_is_explained(
    db: Database, client: ScriptedLLM, reason: str
) -> None:
    created, gateway = await llm_tenant(db, client)
    incident_id = await incident(db, created, OUTLIER_LOGS, SAMPLES)
    await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)

    fixed = await repair.fix_step(db, created.tenant.id, incident_id, REPO, gateway=gateway)

    assert fixed.outcome == "no_catalogue_fix"
    assert fixed.detail is not None and reason in fixed.detail
    if "sans proposer" not in reason:
        assert "« m »" in fixed.detail  # le profil en cause est nommé


async def test_a_model_never_called_says_so(db: Database) -> None:
    """Sans profil affecté à la génération de correctifs, LM Studio ne reçoit rien : la note
    le dit, au lieu de laisser chercher dans les journaux du serveur de modèles."""
    client = ScriptedLLM()
    created, gateway = await llm_tenant(db, client)
    actor = Actor(type="user", id=created.owner.id)
    await profiles.assign(db, created.tenant.id, actor, "fix_generation", [])
    incident_id = await incident(db, created, OUTLIER_LOGS, SAMPLES)
    await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)

    fixed = await repair.fix_step(db, created.tenant.id, incident_id, REPO, gateway=gateway)

    assert fixed.outcome == "no_catalogue_fix" and client.prompts == []
    assert fixed.detail is not None and "aucun profil LLM actif affecté" in fixed.detail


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


def test_explanation_cites_only_what_it_received() -> None:
    source = 'column "amount_eur" does not exist ; montant 100000000'
    assert assist.grounded("La colonne « amount_eur » a disparu de la source.", source)
    assert assist.grounded("Montant de 100000000 ou plus.", source)
    assert not assist.grounded("La colonne « montant_ttc » la remplace.", source)
    assert not assist.grounded("Le lot `orders_2026` est en cause.", source)
    assert not assist.grounded("Depuis la commande 4242.", source)


async def explaining_tenant(db: Database, client: ScriptedLLM) -> tuple[TenantWithOwner, Gateway]:
    created, gateway = await llm_tenant(db, client)
    actor = Actor(type="user", id=created.owner.id)
    async with db.tenant(created.tenant.id) as conn:
        cur = await conn.execute("select id from app.llm_profiles limit 1")
        row = await cur.fetchone()
    assert row is not None
    await profiles.assign(db, created.tenant.id, actor, "explanation", [row["id"]])
    return created, gateway


RENAMED_LOGS = 'ERROR:  column "amount_eur" does not exist (client jean.dupont@exemple.fr)'


async def test_rule_diagnosis_is_explained_in_plain_language(db: Database) -> None:
    text = (
        "La colonne « amount_eur » n'existe plus dans la table source. Elle a sans doute été "
        "renommée ou retirée par le producteur des données : vérifiez avec lui son nouveau nom."
    )
    client = ScriptedLLM({"explanation": text})
    created, gateway = await explaining_tenant(db, client)
    incident_id = await incident(db, created, RENAMED_LOGS)

    result = await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)

    assert result.diagnosis is not None
    # La cause, la confiance et la méthode restent celles des règles.
    assert result.diagnosis.method == "rules" and result.diagnosis.confidence == 0.9
    assert result.diagnosis.explanation == text
    [prompt] = client.prompts
    assert "jean.dupont@exemple.fr" not in prompt and '"preuves"' in prompt
    stored = await diagnosis.latest_diagnosis(db, created.tenant.id, created.owner.id, incident_id)
    assert stored is not None and stored.explanation == text


async def test_ungrounded_explanation_is_dropped(db: Database) -> None:
    client = ScriptedLLM({"explanation": "La colonne « montant_ttc » remplace l'ancienne."})
    created, gateway = await explaining_tenant(db, client)
    incident_id = await incident(db, created, RENAMED_LOGS)

    result = await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)

    assert result.diagnosis is not None and result.diagnosis.explanation is None
    assert result.diagnosis.cause  # le diagnostic des règles reste entier


def test_model_explanation_is_inert_in_the_pull_request() -> None:
    from autorepair_core.agent.submit import Risk, pull_request_body

    fix = {
        "pipeline_name": "Ventes",
        "error_message": "boom",
        "cause": "Cause des règles.",
        "explanation": "Prévenez @acme/data <img src=x onerror=alert(1)>\n> fin de citation",
        "category": "schema",
        "subcategory": "column_renamed",
        "rule_id": "fix.rename_column",
        "summary": "Renommer.",
        "notes": [],
    }
    risk = Risk(confidence=0.8, level="low", files=["m.sql"], new_files=[], reasons=[])

    body = pull_request_body(fix, risk, [])

    quoted = next(line for line in body.splitlines() if line.startswith("> Prévenez"))
    assert "@acme" not in quoted and "<img" not in quoted
    assert "&lt;img" in quoted and "&gt; fin de citation" in quoted
    assert "_Explication rédigée par le modèle de langage._" in body
    assert "Explication" not in pull_request_body({**fix, "explanation": None}, risk, [])


async def test_a_validated_fix_is_reused_for_the_same_failure(db: Database) -> None:
    from autorepair_core import administration
    from autorepair_core.agent import memory

    client = ScriptedLLM(
        {
            "summary": "Écarter les montants hors limites.",
            "confidence": 0.9,
            "files": [{"path": "models/marts/fct_orders.sql", "content": FILTERED}],
            "notes": [],
        }
    )
    created, gateway = await llm_tenant(db, client)
    tid, owner = created.tenant.id, created.owner.id
    first = await incident(db, created, OUTLIER_LOGS, SAMPLES)
    await diagnosis.qualify_incident(db, tid, first)
    original = (await repair.fix_step(db, tid, first, REPO, gateway=gateway)).fix
    assert original is not None and original.origin == "llm"
    # Correctif validé puis vérifié : il entre en mémoire comme réparé.
    async with db.tenant(tid) as conn:
        await conn.execute("update app.fixes set status = 'applied' where id = %s", (original.id,))
        cur = await conn.execute("select signature from app.incidents where id = %s", (first,))
        signature = (await cur.fetchone())["signature"]
        await memory.remember(
            conn, incident_id=first, signature=signature, category="values",
            subcategory="outlier", summary="numeric field overflow", outcome="fixed",
            fix={"fix_id": str(original.id)},
        )  # fmt: skip
        await conn.execute("update app.incidents set status = 'resolved' where id = %s", (first,))

    # La même panne revient : le correctif est réappliqué sans appel au LLM.
    second = await incident(db, created, OUTLIER_LOGS, SAMPLES)
    await diagnosis.qualify_incident(db, tid, second)
    reused = await repair.fix_step(db, tid, second, REPO, gateway=gateway)
    assert reused.outcome == "proposed" and reused.fix is not None
    assert reused.fix.origin == "memory" and len(client.prompts) == 1
    assert reused.fix.parameters["reused_fix_id"] == str(original.id)
    assert reused.fix.diff == original.diff
    tested = await verify.test_step(db, tid, second, LocalRunner(timeout=60))
    assert tested.outcome == "passed"

    # Le dépôt a changé depuis : le diff ne s'applique plus, le LLM reprend la main.
    async with db.tenant(tid) as conn:
        await conn.execute("update app.incidents set status = 'resolved' where id = %s", (second,))
    changed = Repo({**REPO.files, "models/marts/fct_orders.sql": MODEL + "-- modifié\n"})
    client.answers.append(
        {
            "summary": "Autre.",
            "confidence": 0.9,
            "files": [{"path": "models/marts/fct_orders.sql", "content": FILTERED}],
            "notes": [],
        }
    )
    moved = await incident(db, created, OUTLIER_LOGS, SAMPLES)
    await diagnosis.qualify_incident(db, tid, moved)
    regenerated = await repair.fix_step(db, tid, moved, changed, gateway=gateway)
    assert regenerated.fix is not None and regenerated.fix.origin == "llm"
    async with db.tenant(tid) as conn:
        await conn.execute("update app.incidents set status = 'resolved' where id = %s", (moved,))

    # Réutilisation désactivée par la politique : le LLM reprend la main.
    await administration.update_policy(
        db, tid, Actor(type="user", id=owner), administration.Policy(reuse_min_similarity=None)
    )
    client.answers.append(
        {
            "summary": "Autre.",
            "confidence": 0.9,
            "files": [{"path": "models/marts/fct_orders.sql", "content": FILTERED}],
            "notes": [],
        }
    )
    third = await incident(db, created, OUTLIER_LOGS, SAMPLES)
    await diagnosis.qualify_incident(db, tid, third)
    fresh = await repair.fix_step(db, tid, third, REPO, gateway=gateway)
    assert fresh.fix is not None and fresh.fix.origin == "llm"


RENAME_LOGS = "\n".join(
    [
        "12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)",
        '  column "amount_eur" does not exist',
        '  HINT:  Perhaps you meant to reference the column "stg_orders.amount".',
    ]
)


async def llm_engine(db: Database, client: ScriptedLLM) -> tuple[TenantWithOwner, Gateway]:
    created, gateway = await llm_tenant(db, client)
    actor = Actor(type="user", id=created.owner.id)
    await administration.update_policy(db, created.tenant.id, actor, Policy(agent_engine="llm"))
    return created, gateway


async def test_llm_engine_asks_the_model_first_even_for_a_known_failure(db: Database) -> None:
    renamed = MODEL.replace("    amount_eur\n", "    amount as amount_eur\n")
    client = ScriptedLLM(
        {
            "category": "schema",
            "subcategory": "renamed_column",
            "cause": "La colonne amount_eur s'appelle désormais amount.",
            "confidence": 0.9,
            "evidence": {"column": "amount_eur"},
        },
        {
            "summary": "Lire la colonne renommée.",
            "confidence": 0.9,
            "files": [{"path": "models/marts/fct_orders.sql", "content": renamed}],
            "notes": [],
        },
    )
    created, gateway = await llm_engine(db, client)
    incident_id = await incident(db, created, RENAME_LOGS)

    result = await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)
    fixed = await repair.fix_step(db, created.tenant.id, incident_id, REPO, gateway=gateway)

    assert result.diagnosis is not None and result.diagnosis.method == "llm"
    assert fixed.fix is not None and (fixed.fix.origin, fixed.fix.rule_id) == ("llm", None)
    assert len(client.prompts) == 2


async def test_llm_engine_falls_back_on_rules_and_catalogue(db: Database) -> None:
    created, gateway = await llm_engine(db, ScriptedLLM('{"category": "nimporte"}', "{}"))
    incident_id = await incident(db, created, RENAME_LOGS)

    result = await diagnosis.qualify_incident(db, created.tenant.id, incident_id, gateway=gateway)
    fixed = await repair.fix_step(db, created.tenant.id, incident_id, REPO, gateway=gateway)

    assert result.diagnosis is not None and result.diagnosis.method == "rules"
    assert fixed.fix is not None and fixed.fix.rule_id == "fix.rename_column"


async def test_state_graph_is_the_default_engine(db: Database) -> None:
    created = await make_tenant(db)
    policy = await administration.get_policy(db, created.tenant.id, created.owner.id)
    assert policy.agent_engine == "state_graph"
    with pytest.raises(ValueError):
        Policy.model_validate({"agent_engine": "autre"})
