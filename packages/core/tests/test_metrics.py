# ruff: noqa: E501
import psycopg
import pytest
from agent_loop import MODEL, run, submitted_fix
from core_factories import make_tenant
from fake_github import FakeGitHub, private_key_pem

from autorepair_core import metrics
from autorepair_core.db import Database
from autorepair_core.fixes.service import list_fixes
from autorepair_core.git import webhooks
from autorepair_core.git.github import GitHubApp

KEY = private_key_pem()


@pytest.fixture
async def github() -> GitHubApp:
    fake = FakeGitHub({"dbt_project.yml": "name: shop\n", "models/marts/fct_orders.sql": MODEL})
    app = GitHubApp(
        app_id="123",
        private_key=KEY,
        client_id="c",
        client_secret="s",
        api_url="https://api.github.test",
        web_url="https://github.test",
        transport=fake.transport(),
    )
    yield app  # type: ignore[misc]
    await app.close()


async def test_dashboard_follows_an_incident_to_resolution(db: Database, github: GitHubApp) -> None:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    [fix] = await list_fixes(db, tid, owner, incident_id)
    pending = await metrics.dashboard(db, tid, owner)
    assert (pending.open_incidents, pending.closed_incidents, pending.repair_rate) == (1, 0, None)
    assert pending.mean_time_to_validation_minutes is not None
    assert pending.fixes_by_origin == {"rule": 1}

    event = {"action": "closed", "installation": {"id": 42}, "repository": {"full_name": "acme/shop"}, "sender": {"login": "ada"},
             "pull_request": {"number": fix.pr_number, "merged": True, "head": {"ref": fix.branch}, "merged_by": {"login": "ada"}}}  # fmt: skip
    await webhooks.handle(db, "pull_request", event)
    await run(db, tid, failed=False)

    done = await metrics.dashboard(db, tid, owner)
    assert (done.open_incidents, done.closed_incidents, done.repair_rate) == (0, 1, 1.0)
    assert (done.applied_fixes, done.false_corrections, done.false_correction_rate) == (1, 0, 0.0)
    assert done.incidents_by_status == {"resolved": 1}
    assert done.mean_time_to_resolution_minutes is not None


async def test_empty_dashboard(db: Database) -> None:
    created = await make_tenant(db)
    board = await metrics.dashboard(db, created.tenant.id, created.owner.id)
    assert (
        board.open_incidents,
        board.repair_rate,
        board.false_correction_rate,
        board.llm_cost,
    ) == (0, None, None, 0)


async def test_purge_respects_retention(db: Database, admin_url: str) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id
    recent = (await run(db, tid)).run_id
    old = (await run(db, tid)).run_id
    with psycopg.connect(admin_url) as conn:
        conn.execute(
            "update app.runs set received_at = now() - interval '91 days' where id = %s", (old,)
        )
        conn.execute(
            "insert into app.llm_calls (tenant_id, task, status, prompt, response, cost, created_at) values "
            "(%s, 'qualification', 'ok', '[]', 'vieux', 0.5, now() - interval '31 days'), "
            "(%s, 'qualification', 'ok', '[]', 'recent', 0.5, now())",
            (tid, tid),
        )

    removed = await metrics.purge_expired(db)

    assert removed["runs"] >= 1 and removed["llm_prompts"] >= 1
    assert {"run_files", "webhook_deliveries", "rate_counters"} <= set(removed)
    with psycopg.connect(admin_url) as conn:
        runs = {
            r[0]
            for r in conn.execute("select id from app.runs where tenant_id = %s", (tid,)).fetchall()
        }
        calls = conn.execute(
            "select response, cost::float from app.llm_calls where tenant_id = %s order by created_at",
            (tid,),
        ).fetchall()
    assert recent in runs and old not in runs
    # Le prompt expiré disparaît, la métrique de coût reste.
    assert calls == [(None, 0.5), ("recent", 0.5)]
