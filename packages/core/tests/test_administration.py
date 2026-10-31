# ruff: noqa: E501
"""Espace d'administration (F-38) : politique, conservation, export et suppression."""

import json
import os
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from agent_loop import MODEL, run, submitted_fix, tested_fix
from core_factories import make_tenant
from fake_github import FakeGitHub, private_key_pem
from pydantic import ValidationError

from autorepair_core import administration, metrics, validation
from autorepair_core.administration import AdministrationError, Policy
from autorepair_core.agent import submit
from autorepair_core.agent.assist import qualification_payload
from autorepair_core.db import Database
from autorepair_core.fixes.service import list_fixes
from autorepair_core.git import decisions
from autorepair_core.git.github import GitHubApp
from autorepair_core.git.hosting import GitHosting
from autorepair_core.sandbox.job import SampleTable
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy import audit, service, service_accounts
from autorepair_core.tenancy.models import Actor
from autorepair_core.tenancy.permissions import Permission


@pytest.fixture
def fake() -> FakeGitHub:
    return FakeGitHub({"dbt_project.yml": "name: shop\n", "models/marts/fct_orders.sql": MODEL})


@pytest.fixture
async def github(fake: FakeGitHub) -> GitHubApp:
    app = GitHubApp(
        app_id="123",
        private_key=private_key_pem(),
        client_id="cid",
        client_secret="cs",
        api_url="https://api.github.test",
        web_url="https://github.test",
        transport=fake.transport(),
    )
    yield app  # type: ignore[misc]
    await app.close()


def admin_sql(admin_url: str, query: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    with psycopg.connect(admin_url, autocommit=True) as conn:
        cur = conn.execute(query, params)  # type: ignore[call-overload]
        return cur.fetchall() if cur.description else []


async def test_policy_defaults_update_and_audit(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    assert await administration.get_policy(db, tid, created.owner.id) == Policy()

    updated = await administration.update_policy(
        db,
        tid,
        actor,
        Policy(min_fix_confidence=0.8, sensitive_columns=["Code_Client"], runs_retention_days=30),
    )

    assert updated.sensitive_columns == ["code_client"] and updated.runs_retention_days == 30
    events = await audit.list_events(db, tid, created.owner.id)
    assert events[-1].action == "policy.updated"
    assert events[-1].data["min_fix_confidence"] == {"avant": 0.0, "apres": 0.8}
    # Les durées par défaut ne peuvent que raccourcir.
    with pytest.raises(ValidationError):
        Policy(runs_retention_days=365)


def test_marked_columns_are_masked_before_the_llm() -> None:
    tables = {"stg": SampleTable(columns=["code_client", "montant"], rows=[["C-88213", 10]])}
    plain = qualification_payload({"error_message": "x"}, tables)("masked")
    masked = qualification_payload({"error_message": "x"}, tables, ["code_client"])("masked")
    assert "C-88213" in json.dumps(plain)
    assert "C-88213" not in json.dumps(masked) and "10" in json.dumps(masked)


async def test_a_fix_beyond_the_policy_is_held(db: Database, github: GitHubApp) -> None:
    created, incident_id = await tested_fix(db, github)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    await administration.update_policy(db, tid, actor, Policy(min_fix_confidence=0.99))

    result = await submit.submit_step(db, tid, incident_id, submit.GitHubSubmitter(db, github))

    assert result.outcome == "held_by_policy"
    [fix] = await list_fixes(db, tid, created.owner.id, incident_id)
    # Pas de Pull Request, mais le correctif attend la décision dans la file de validation.
    assert result.queued is True
    assert fix.status == "submitted" and fix.pr_url is None
    events = await audit.list_events(db, tid, created.owner.id)
    held = next(e for e in events if e.action == "fix.held_by_policy")
    assert "sous le seuil du tenant" in held.data["reasons"][0]
    assert events[-1].action == "fix.submitted"
    assert events[-1].data["without_pull_request"] == "held_by_policy"
    [queued] = await list_fixes(db, tid, created.owner.id, incident_id)
    assert queued.pr_skipped_reason == "held_by_policy"
    queue = await validation.pending_fixes(db, tid, created.owner.id, can_decide=True)
    assert [item.fix_id for item in queue.items] == [fix.id]

    # Sans Pull Request, le rejet se fait dans l'interface seule.
    class NoHosting:
        async def close(self, *args: object) -> None:
            raise AssertionError("pas de Pull Request à fermer")

    await decisions.reject(db, NoHosting(), tid, created.owner.id, fix.id, "trop risqué")  # type: ignore[arg-type]
    [rejected] = await list_fixes(db, tid, created.owner.id, incident_id)
    assert rejected.status == "rejected"


async def test_samples_kept_when_the_policy_asks(
    db: Database, github: GitHubApp, admin_url: str
) -> None:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    await administration.update_policy(
        db, tid, Actor(type="user", id=owner), Policy(keep_samples=True)
    )
    [fix] = await list_fixes(db, tid, owner, incident_id)

    await decisions.reject(db, GitHosting(db, github), tid, owner, fix.id, "Pas maintenant")

    [(count,)] = admin_sql(
        admin_url,
        "select count(*) from app.run_samples s join app.runs r on r.id = s.run_id where r.incident_id = %s",
        (incident_id,),
    )
    assert count == 1


async def test_purge_follows_each_tenant_policy(db: Database, admin_url: str) -> None:
    short, default = await make_tenant(db), await make_tenant(db)
    await administration.update_policy(
        db,
        short.tenant.id,
        Actor(type="user", id=short.owner.id),
        Policy(runs_retention_days=1, incidents_retention_days=30),
    )
    for created in (short, default):
        await run(db, created.tenant.id)
        incident = (await run(db, created.tenant.id)).incident_id
        assert incident is not None
        admin_sql(
            admin_url,
            "update app.incidents set status = 'resolved', resolved_at = now() - interval '40 days' where id = %s",
            (incident,),
        )
        admin_sql(
            admin_url,
            "update app.runs set received_at = now() - interval '5 days' where tenant_id = %s",
            (created.tenant.id,),
        )

    removed = await metrics.purge_expired(db)

    assert removed["runs"] >= 2 and removed["incidents"] >= 1
    rows = dict(
        admin_sql(
            admin_url,
            "select tenant_id, count(*) from app.runs where tenant_id = any(%s) group by 1",
            ([short.tenant.id, default.tenant.id],),
        )
    )
    assert rows == {default.tenant.id: 2}
    [(incidents,)] = admin_sql(
        admin_url, "select count(*) from app.incidents where tenant_id = %s", (default.tenant.id,)
    )
    assert incidents == 1


async def test_export_contains_everything_but_secrets(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    await store.put(tid, actor, "llm.cle", "sk-tres-secret-0123456789")
    account = await service_accounts.create_service_account(
        db, tid, created.owner.id, "ingestion", frozenset({Permission.EVENTS_INGEST})
    )
    _, raw_key = await service_accounts.create_api_key(
        db, tid, created.owner.id, account.id, timedelta(days=1)
    )
    await run(db, tid)

    lines = [json.loads(line) async for line in administration.export_data(db, tid, actor)]

    assert lines[0]["format"] == administration.EXPORT_FORMAT
    tables = {line["table"] for line in lines[1:]}
    assert {
        "tenants",
        "users",
        "pipelines",
        "incidents",
        "runs",
        "api_keys",
        "audit_events",
    } <= tables
    assert not tables & {"secrets", "tenant_keys", "rate_counters"}
    text = json.dumps(lines)
    assert "secret_hash" not in text and "token_hash" not in text
    assert "sk-tres-secret" not in text and raw_key not in text
    events = await audit.list_events(db, tid, created.owner.id)
    assert any(e.action == "tenant.data_exported" for e in events)


async def test_deletion_is_scheduled_cancellable_then_erases(db: Database, admin_url: str) -> None:
    created, other = await make_tenant(db), await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    await store.put(tid, actor, "llm.cle", "sk-a-effacer-0123456789")
    await run(db, tid)
    await run(db, other.tenant.id)

    with pytest.raises(AdministrationError):
        await administration.request_deletion(db, tid, actor, "mauvais-identifiant")
    status = await administration.request_deletion(db, tid, actor, created.tenant.slug)
    assert status.scheduled_for is not None
    membership = await service.get_membership(db, tid, created.owner.id)
    assert membership is not None and membership.tenant.agent_paused
    with pytest.raises(AdministrationError):
        await administration.request_deletion(db, tid, actor, created.tenant.slug)
    await administration.cancel_deletion(db, tid, actor)
    # Pas encore échue : rien n'est effacé.
    await administration.request_deletion(db, tid, actor, created.tenant.slug)
    assert tid not in await administration.erase_due_tenants(db)

    admin_sql(
        admin_url,
        "update app.tenants set deletion_scheduled_for = now() - interval '1 minute' where id = %s",
        (tid,),
    )
    assert await administration.erase_due_tenants(db) == [tid]

    assert await service.get_membership(db, tid, created.owner.id) is None
    remaining = admin_sql(
        admin_url,
        """
        select 'memberships', count(*) from app.memberships where tenant_id = %(t)s
        union all select 'roles', count(*) from app.roles where tenant_id = %(t)s
        union all select 'pipelines', count(*) from app.pipelines where tenant_id = %(t)s
        union all select 'incidents', count(*) from app.incidents where tenant_id = %(t)s
        union all select 'runs', count(*) from app.runs where tenant_id = %(t)s
        union all select 'secrets', count(*) from app.secrets where tenant_id = %(t)s
        union all select 'tenant_keys', count(*) from app.tenant_keys where tenant_id = %(t)s
        """,
        {"t": tid},  # type: ignore[arg-type]
    )
    assert all(count == 0 for _, count in remaining), remaining
    # Le journal d'audit reste, intact, et trace l'effacement.
    [(last, broken)] = admin_sql(
        admin_url,
        "select (select action from app.audit_events where tenant_id = %s order by seq desc limit 1), "
        "app.verify_audit_chain(%s)",
        (tid, tid),
    )
    assert (last, broken) == ("tenant.erased", None)
    # L'autre tenant n'est pas touché.
    [(kept,)] = admin_sql(
        admin_url, "select count(*) from app.runs where tenant_id = %s", (other.tenant.id,)
    )
    assert kept == 1
