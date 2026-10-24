# ruff: noqa: E501
"""Connexion GitLab par jeton de projet ou de groupe (F-06), de l'échec à la Merge Request."""

import os
import secrets
from uuid import UUID

import pytest
from core_factories import make_tenant
from fake_gitlab import FakeGitLab

from autorepair_core import pipelines
from autorepair_core.agent import diagnosis, repair, submit, verify
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import RunEvent
from autorepair_core.fixes.service import list_fixes
from autorepair_core.git import connections, decisions, webhooks
from autorepair_core.git.connections import InstallationRejectedError
from autorepair_core.git.gitlab import GitLabClient, GitLabError, check_project
from autorepair_core.git.hosting import GitHosting
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

TOKEN = "glpat-projet-0000000000"
MODEL = "{{ config(materialized='table') }}\nselect\n    order_id,\n    amount_eur\nfrom {{ ref('stg_orders') }}\n"
FILES: dict[str, str | bytes] = {
    "dbt_project.yml": "name: shop\n",
    "models/marts/fct_orders.sql": MODEL,
}
LOGS = "\n".join(
    [
        "12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)",
        '  column "amount_eur" does not exist',
        '  HINT:  Perhaps you meant to reference the column "stg_orders.amount".',
    ]
)


def factory(fake: FakeGitLab):  # type: ignore[no-untyped-def]
    return lambda base_url, token: GitLabClient(base_url, token, fake.transport())


@pytest.mark.parametrize("path", ["acme", "../etc/passwd", "acme/..", "ac me/shop"])
def test_project_paths_are_checked(path: str) -> None:
    with pytest.raises(GitLabError):
        check_project(path)
    assert check_project("acme/data/shop") == "acme%2Fdata%2Fshop"


async def test_only_a_project_or_group_token_is_accepted(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))

    personal = FakeGitLab(FILES, token=TOKEN, bot=False)
    with pytest.raises(InstallationRejectedError, match="jeton personnel"):
        await connections.connect_gitlab(
            db,
            store,
            tid,
            actor,
            base_url="https://gitlab.test",
            token=TOKEN,
            gitlab=factory(personal),
        )
    with pytest.raises(InstallationRejectedError, match="https"):
        await connections.connect_gitlab(
            db,
            store,
            tid,
            actor,
            base_url="http://gitlab.test",
            token=TOKEN,
            gitlab=factory(personal),
        )

    bot = FakeGitLab(FILES, token=TOKEN)
    connected = await connections.connect_gitlab(
        db, store, tid, actor, base_url="https://gitlab.test/", token=TOKEN, gitlab=factory(bot)
    )
    assert connected.connection.account_login == "project_42_bot"
    assert connected.connection.base_url == "https://gitlab.test"
    assert await store.get(tid, connections.GITLAB_VAULT_ENTRY) == TOKEN
    assert await webhooks.gitlab_tenant(db, connected.webhook_token) == tid
    assert await webhooks.gitlab_tenant(db, "mauvais-secret") is None
    [listed] = await connections.list_connections(db, tid, created.owner.id)
    assert listed.provider == "gitlab"
    async with db.tenant(tid) as conn:
        cur = await conn.execute(
            "select string_agg(t::text, ' ') as dump from app.git_connections t"
        )
        assert TOKEN not in str((await cur.fetchone())["dump"])

    assert await connections.disconnect_gitlab(db, store, tid, actor)
    assert await webhooks.gitlab_tenant(db, connected.webhook_token) is None


async def gitlab_incident(db: Database) -> tuple[UUID, UUID, UUID, FakeGitLab, GitHosting, str]:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    actor = Actor(type="user", id=owner)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    fake = FakeGitLab(FILES, token=TOKEN)
    connected = await connections.connect_gitlab(
        db, store, tid, actor, base_url="https://gitlab.test", token=TOKEN, gitlab=factory(fake)
    )
    pipeline = await pipelines.create_pipeline(
        db,
        tid,
        actor,
        name="Marts",
        orchestrator="dbt",
        external_id="marts",
        repository="acme/shop",
    )
    await pipelines.update_pipeline(db, tid, actor, pipeline.id, git_provider="gitlab")
    event = RunEvent.model_validate(
        {
            "pipeline": {"external_id": "marts", "orchestrator": "dbt"},
            "run": {"external_id": secrets.token_hex(4)},
            "logs": LOGS,
            "samples": {
                "stg_orders": {"columns": ["order_id", "amount"], "rows": [[1, 10.5], [2, 7.0]]}
            },
        }
    )
    incident_id = (await detection.ingest_run(db, tid, Actor(type="system"), event)).incident_id
    assert incident_id is not None
    hosting = GitHosting(db, None, store, factory(fake))
    await diagnosis.qualify_incident(db, tid, incident_id)
    fixed = await repair.fix_step(db, tid, incident_id, hosting)
    assert fixed.outcome == "proposed"
    assert (
        await verify.test_step(db, tid, incident_id, LocalRunner(timeout=60))
    ).outcome == "passed"
    result = await submit.submit_step(db, tid, incident_id, hosting)
    assert result.outcome == "submitted"
    return tid, owner, incident_id, fake, hosting, connected.webhook_token


async def test_full_loop_from_failure_to_merge_request(db: Database) -> None:
    tid, owner, incident_id, fake, _, webhook_token = await gitlab_incident(db)

    [branch] = fake.branches
    assert branch == {"branch": f"autorepair/incident-{str(incident_id)[:8]}-1", "ref": "base-sha"}
    [commit] = fake.commits
    [action] = commit["actions"]
    assert (action["action"], action["file_path"]) == ("update", "models/marts/fct_orders.sql")
    assert "    amount as amount_eur\n" in action["content"]
    [mr] = fake.merge_requests
    assert (mr["target_branch"], mr["source_branch"]) == ("main", branch["branch"])
    assert "Rien n'a été appliqué" in mr["description"]
    [fix] = await list_fixes(db, tid, owner, incident_id)
    assert (fix.status, fix.pr_number) == ("submitted", 3)
    assert fix.pr_url == "https://gitlab.test/acme/shop/-/merge_requests/3"

    # Fusion dans GitLab : le webhook enregistre l'approbation.
    payload = {
        "object_kind": "merge_request",
        "user": {"username": "marie"},
        "project": {"path_with_namespace": "acme/shop"},
        "object_attributes": {"iid": 3, "action": "merge", "source_branch": branch["branch"]},
    }
    assert await webhooks.gitlab_tenant(db, webhook_token) == tid
    assert await webhooks.handle_gitlab(db, tid, "Push Hook", payload) == ("ignored", None)
    assert await webhooks.handle_gitlab(db, tid, "Merge Request Hook", payload) == (
        "approved",
        fix.id,
    )
    [fix] = await list_fixes(db, tid, owner, incident_id)
    assert fix.status == "applied"
    events = await audit.list_events(db, tid, owner)
    approved = [e for e in events if e.action == "fix.approved"]
    assert approved and approved[-1].data["channel"] == "gitlab"


async def test_ui_decisions_go_through_the_merge_request(db: Database) -> None:
    tid, owner, incident_id, fake, hosting, _ = await gitlab_incident(db)
    [fix] = await list_fixes(db, tid, owner, incident_id)

    await decisions.reject(db, hosting, tid, owner, fix.id, "Le contrat de données l'interdit")

    assert fake.notes == [
        "Correctif rejeté depuis le pipeline auto-réparateur : Le contrat de données l'interdit"
    ]
    assert fake.closed == [3]
    [fix] = await list_fixes(db, tid, owner, incident_id)
    assert fix.status == "rejected"
