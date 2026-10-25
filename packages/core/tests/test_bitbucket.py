# ruff: noqa: E501
"""Connexion Bitbucket Cloud par jeton d'accès (F-06), de l'échec à la Pull Request."""

import hashlib
import hmac
import json
import os
import secrets
from uuid import UUID

import pytest
from core_factories import make_tenant
from fake_bitbucket import FakeBitbucket

from autorepair_core import pipelines
from autorepair_core.agent import diagnosis, repair, submit, verify
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import RunEvent
from autorepair_core.fixes.service import list_fixes
from autorepair_core.git import connections, decisions, webhooks
from autorepair_core.git.bitbucket import BitbucketClient, BitbucketError, check_repository
from autorepair_core.git.connections import InstallationRejectedError
from autorepair_core.git.hosting import GitHosting
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

TOKEN = "bitbucket-depot-0000000000"
MODEL = "{{ config(materialized='table') }}\nselect\n    order_id,\n    amount_eur\nfrom {{ ref('stg_orders') }}\n"
FILES = {
    "dbt_project.yml": "name: shop\n",
    "models/marts/fct_orders.sql": MODEL,
    "README.md": "Démo\n",
}
LOGS = "\n".join(
    [
        "12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)",
        '  column "amount_eur" does not exist',
        '  HINT:  Perhaps you meant to reference the column "stg_orders.amount".',
    ]
)


def factory(fake: FakeBitbucket):  # type: ignore[no-untyped-def]
    return lambda token: BitbucketClient(token, fake.transport())


@pytest.mark.parametrize("name", ["acme", "../etc/passwd", "acme/..", "ac me/shop", "a/b/c"])
def test_repository_names_are_checked(name: str) -> None:
    with pytest.raises(BitbucketError):
        check_repository(name)
    assert check_repository("acme/shop") == "acme/shop"


async def test_workspace_reads_text_files_and_stays_on_the_api_host() -> None:
    fake = FakeBitbucket(FILES, token=TOKEN)
    client = BitbucketClient(TOKEN, fake.transport())
    workspace = await client.workspace("acme/shop")
    assert set(workspace.paths()) == set(FILES)  # ni fichier caché, ni binaire
    assert (workspace.branch, workspace.revision) == ("main", "base-sha")

    fake.hostile_next = True
    with pytest.raises(BitbucketError, match="hors de l'API"):
        await client.workspace("acme/shop")
    await client.close()


async def test_connection_keeps_the_token_in_the_vault(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    fake = FakeBitbucket(FILES, token=TOKEN)

    with pytest.raises(InstallationRejectedError, match="aucun dépôt"):
        await connections.connect_bitbucket(
            db, store, tid, actor, workspace="vide", token=TOKEN, bitbucket=factory(fake)
        )
    with pytest.raises(InstallationRejectedError, match="401"):
        await connections.connect_bitbucket(
            db, store, tid, actor, workspace="acme", token="mauvais-jeton", bitbucket=factory(fake)
        )

    connected = await connections.connect_bitbucket(
        db, store, tid, actor, workspace="acme", token=TOKEN, bitbucket=factory(fake)
    )
    assert connected.connection.provider == "bitbucket"
    assert connected.connection.account_login == "acme"
    assert await store.get(tid, connections.BITBUCKET_VAULT_ENTRY) == TOKEN
    async with db.tenant(tid) as conn:
        cur = await conn.execute(
            "select string_agg(t::text, ' ') as dump from app.git_connections t"
        )
        dump = str((await cur.fetchone())["dump"])
    assert TOKEN not in dump and connected.webhook_token not in dump

    body = b'{"x": 1}'
    good = "sha256=" + hmac.new(connected.webhook_token.encode(), body, hashlib.sha256).hexdigest()
    assert await webhooks.bitbucket_signed(db, store, tid, body, good)
    assert not await webhooks.bitbucket_signed(db, store, tid, body, "sha256=00")
    assert not await webhooks.bitbucket_signed(db, store, tid, body, None)
    other = await make_tenant(db)
    assert not await webhooks.bitbucket_signed(db, store, other.tenant.id, body, good)

    assert await connections.disconnect_token_host(db, store, tid, actor, "bitbucket")
    assert not await webhooks.bitbucket_signed(db, store, tid, body, good)


async def bitbucket_incident(db: Database) -> tuple[UUID, UUID, UUID, FakeBitbucket, GitHosting]:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    actor = Actor(type="user", id=owner)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    fake = FakeBitbucket(FILES, token=TOKEN)
    await connections.connect_bitbucket(
        db, store, tid, actor, workspace="acme", token=TOKEN, bitbucket=factory(fake)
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
    await pipelines.update_pipeline(db, tid, actor, pipeline.id, git_provider="bitbucket")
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
    hosting = GitHosting(db, None, store, bitbucket=factory(fake))
    await diagnosis.qualify_incident(db, tid, incident_id)
    assert (await repair.fix_step(db, tid, incident_id, hosting)).outcome == "proposed"
    assert (
        await verify.test_step(db, tid, incident_id, LocalRunner(timeout=60))
    ).outcome == "passed"
    assert (await submit.submit_step(db, tid, incident_id, hosting)).outcome == "submitted"
    return tid, owner, incident_id, fake, hosting


async def test_full_loop_from_failure_to_pull_request(db: Database) -> None:
    tid, owner, incident_id, fake, _ = await bitbucket_incident(db)

    [commit] = fake.commits
    fields = dict(commit)
    branch = f"autorepair/incident-{str(incident_id)[:8]}-1"
    assert (fields["branch"], fields["parents"]) == (branch, "base-sha")
    assert "    amount as amount_eur\n" in fields["models/marts/fct_orders.sql"]
    [pull] = fake.pull_requests
    assert pull["destination"] == {"branch": {"name": "main"}}
    assert pull["source"] == {"branch": {"name": branch}}
    [fix] = await list_fixes(db, tid, owner, incident_id)
    assert (fix.status, fix.pr_number) == ("submitted", 5)
    assert fix.pr_url == "https://bitbucket.org/acme/shop/pull-requests/5"

    # Fusion dans Bitbucket : le webhook enregistre l'approbation.
    payload = {
        "actor": {"nickname": "marie"},
        "repository": {"full_name": "acme/shop"},
        "pullrequest": {"id": 5, "source": {"branch": {"name": branch}}},
    }
    assert await webhooks.handle_bitbucket(db, tid, "repo:push", payload) == ("ignored", None)
    assert await webhooks.handle_bitbucket(
        db, tid, "pullrequest:fulfilled", json.loads(json.dumps(payload))
    ) == (
        "approved",
        fix.id,
    )
    [fix] = await list_fixes(db, tid, owner, incident_id)
    assert fix.status == "applied"
    approved = [e for e in await audit.list_events(db, tid, owner) if e.action == "fix.approved"]
    assert approved[-1].data["channel"] == "bitbucket"


async def test_ui_decisions_go_through_the_pull_request(db: Database) -> None:
    tid, owner, incident_id, fake, hosting = await bitbucket_incident(db)
    [fix] = await list_fixes(db, tid, owner, incident_id)

    await decisions.approve(db, hosting, tid, owner, fix.id)

    assert fake.merged == [
        {
            "id": 5,
            "merge_strategy": "squash",
            "message": f"fix(autorepair): {fix.summary}",
            "close_source_branch": True,
        }
    ]
    [fix] = await list_fixes(db, tid, owner, incident_id)
    assert fix.status == "applied"


async def test_declined_pull_request_rejects(db: Database) -> None:
    tid, owner, incident_id, fake, hosting = await bitbucket_incident(db)
    [fix] = await list_fixes(db, tid, owner, incident_id)

    await decisions.reject(db, hosting, tid, owner, fix.id, "Hors périmètre")

    assert fake.comments == ["Correctif rejeté depuis le pipeline auto-réparateur : Hors périmètre"]
    assert fake.declined == [5]
    [fix] = await list_fixes(db, tid, owner, incident_id)
    assert fix.status == "rejected"
