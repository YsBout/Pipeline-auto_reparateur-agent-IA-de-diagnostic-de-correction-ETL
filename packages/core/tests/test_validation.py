# ruff: noqa: E501
import hashlib
import hmac
from typing import Any
from uuid import UUID

import psycopg
import pytest
from agent_loop import MODEL, run, submitted_fix
from core_factories import make_tenant
from fake_github import FakeGitHub, private_key_pem

from autorepair_core import validation
from autorepair_core.agent import memory, submit
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.fixes.service import list_fixes
from autorepair_core.git import decisions, webhooks
from autorepair_core.git.github import GitHubApp
from autorepair_core.git.hosting import GitHosting
from autorepair_core.tenancy import audit
from autorepair_core.validation import FixNotSubmittedError, ValidationError

KEY = private_key_pem()


@pytest.fixture
def fake() -> FakeGitHub:
    return FakeGitHub(
        {
            "dbt_project.yml": "name: shop\n",
            "models/marts/fct_orders.sql": MODEL,
        }
    )


@pytest.fixture
async def github(fake: FakeGitHub) -> GitHubApp:
    app = GitHubApp(
        app_id="123",
        private_key=KEY,
        client_id="cid",
        client_secret="cs",
        api_url="https://api.github.test",
        web_url="https://github.test",
        transport=fake.transport(),
    )
    yield app  # type: ignore[misc]
    await app.close()


def pull_request_event(
    number: int, branch: str, *, merged: bool, installation: int = 42
) -> dict[str, Any]:
    return {
        "action": "closed",
        "installation": {"id": installation},
        "repository": {"full_name": "acme/shop"},
        "sender": {"login": "ada"},
        "pull_request": {
            "number": number,
            "merged": merged,
            "head": {"ref": branch},
            "merged_by": {"login": "ada"} if merged else None,
        },
    }


async def fix_of(db: Database, tenant_id: UUID, owner: UUID, incident_id: UUID) -> Any:
    [fix] = await list_fixes(db, tenant_id, owner, incident_id)
    return fix


async def samples_left(admin_url: str, incident_id: UUID) -> int:
    with psycopg.connect(admin_url) as conn:
        row = conn.execute(
            "select count(*) from app.run_samples s join app.runs r on r.id = s.run_id where r.incident_id = %s",
            (incident_id,),
        ).fetchone()
    return int(row[0]) if row else 0


def test_webhook_signature() -> None:
    body = b'{"action":"closed"}'
    good = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
    assert webhooks.valid_signature("s3cret", body, good)
    assert not webhooks.valid_signature("s3cret", body + b" ", good)
    assert not webhooks.valid_signature("s3cret", body, None)
    assert not webhooks.valid_signature("autre", body, good)


async def test_merge_then_successful_run_resolves_and_remembers(
    db: Database, github: GitHubApp, admin_url: str
) -> None:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    fix = await fix_of(db, tid, owner, incident_id)

    assert (
        await webhooks.handle(
            db, "pull_request", pull_request_event(fix.pr_number, fix.branch, merged=True)
        )
        == "approved"
    )
    fix = await fix_of(db, tid, owner, incident_id)
    assert fix.status == "applied"
    assert (await detection.find_incident(db, tid, owner, incident_id)).status == "verifying"  # type: ignore[union-attr]
    # Un webhook en double ne crée pas de seconde décision.
    await webhooks.handle(
        db, "pull_request", pull_request_event(fix.pr_number, fix.branch, merged=True)
    )
    with psycopg.connect(admin_url) as conn:
        rows = conn.execute(
            "select decision, channel, actor_login from app.validations where fix_id = %s",
            (fix.id,),
        ).fetchall()
    assert rows == [("approved", "github", "ada")]

    result = await run(db, tid, failed=False)

    assert result.resolved_incidents == [incident_id]
    assert (await detection.find_incident(db, tid, owner, incident_id)).status == "resolved"  # type: ignore[union-attr]
    assert await samples_left(admin_url, incident_id) == 0
    async with db.tenant(tid) as conn:
        [recalled] = await memory.recall(
            conn,
            signature=fix_signature(admin_url, incident_id),
            category="schema",
            subcategory="column_renamed",
        )
    assert recalled.memory.outcome == "fixed"
    assert recalled.memory.fix is not None and recalled.memory.fix["rule_id"] == "fix.rename_column"
    assert "amount_eur" in recalled.memory.summary and "10.5" not in recalled.memory.summary


def fix_signature(admin_url: str, incident_id: UUID) -> str:
    with psycopg.connect(admin_url) as conn:
        row = conn.execute(
            "select signature from app.incidents where id = %s", (incident_id,)
        ).fetchone()
    assert row is not None
    return str(row[0])


async def test_same_failure_after_merge_triggers_rollback(
    db: Database, github: GitHubApp, fake: FakeGitHub
) -> None:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    fix = await fix_of(db, tid, owner, incident_id)
    await webhooks.handle(
        db, "pull_request", pull_request_event(fix.pr_number, fix.branch, merged=True)
    )
    fake.head_moved = True

    result = await run(db, tid)

    assert result.rollback_fixes == [fix.id]
    assert result.incident_id == incident_id and not result.incident_created
    assert (await fix_of(db, tid, owner, incident_id)).status == "rolled_back"
    assert (await detection.find_incident(db, tid, owner, incident_id)).status == "diagnosed"  # type: ignore[union-attr]

    rollback = await submit.rollback_step(db, tid, fix.id, submit.GitHubSubmitter(db, github))

    assert rollback.outcome == "proposed"
    revert_tree = fake.trees[-1]
    assert revert_tree["base_tree"] == "merged-tree"
    [entry] = revert_tree["tree"]
    assert entry["path"] == "models/marts/fct_orders.sql" and "    amount_eur\n" in entry["content"]
    assert fake.commits[-1]["parents"] == ["merged-sha"]
    assert fake.pulls[-1]["title"].startswith("Retour arrière")
    assert (await fix_of(db, tid, owner, incident_id)).revert_pr_url == rollback.pr_url
    again = await submit.rollback_step(db, tid, fix.id, submit.GitHubSubmitter(db, github))
    assert again.outcome == "already_handled" and len(fake.pulls) == 2

    # La fusion du retour arrière est journalisée.
    number = int(str(rollback.pr_url).rsplit("/", 1)[1])
    assert (
        await webhooks.handle(
            db, "pull_request", pull_request_event(number, "autorepair/revert-x", merged=True)
        )
        == "revert_merged"
    )


async def test_closed_pull_request_rejects(db: Database, github: GitHubApp, admin_url: str) -> None:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    fix = await fix_of(db, tid, owner, incident_id)

    assert (
        await webhooks.handle(
            db, "pull_request", pull_request_event(fix.pr_number, fix.branch, merged=False)
        )
        == "rejected"
    )

    assert (await fix_of(db, tid, owner, incident_id)).status == "rejected"
    incident = await detection.find_incident(db, tid, owner, incident_id)
    assert incident is not None and incident.status == "rejected"
    assert await samples_left(admin_url, incident_id) == 0
    events = await audit.list_events(db, tid, owner)
    assert (events[-1].action, events[-1].data["comment"]) == (
        "fix.rejected",
        "Pull Request fermée sans fusion par ada.",
    )


async def test_webhook_does_not_cross_installations(db: Database, github: GitHubApp) -> None:
    created, incident_id = await submitted_fix(db, github)
    fix = await fix_of(db, created.tenant.id, created.owner.id, incident_id)
    for event in (
        pull_request_event(fix.pr_number, fix.branch, merged=True, installation=999),
        pull_request_event(fix.pr_number, "autre-branche", merged=True),
        pull_request_event(9999, fix.branch, merged=True),
    ):
        assert await webhooks.handle(db, "pull_request", event) == "unknown_pull_request"
    assert (
        await fix_of(db, created.tenant.id, created.owner.id, incident_id)
    ).status == "submitted"


async def test_approve_from_interface_merges(
    db: Database, github: GitHubApp, fake: FakeGitHub, admin_url: str
) -> None:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    fix = await fix_of(db, tid, owner, incident_id)

    await decisions.approve(db, GitHosting(db, github, None), tid, owner, fix.id)

    assert fake.merges[0]["path"] == f"/repos/acme/shop/pulls/{fix.pr_number}/merge"
    assert fake.merges[0]["merge_method"] == "squash"
    assert (await fix_of(db, tid, owner, incident_id)).status == "applied"
    # Le webhook de fusion qui suit ne double pas la décision.
    await webhooks.handle(
        db, "pull_request", pull_request_event(fix.pr_number, fix.branch, merged=True)
    )
    with psycopg.connect(admin_url) as conn:
        rows = conn.execute(
            "select channel, actor_id from app.validations where fix_id = %s", (fix.id,)
        ).fetchall()
    assert rows == [("web", owner)]
    with pytest.raises(FixNotSubmittedError):
        await decisions.approve(db, GitHosting(db, github, None), tid, owner, fix.id)


async def test_reject_from_interface_requires_comment(
    db: Database, github: GitHubApp, fake: FakeGitHub
) -> None:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    fix = await fix_of(db, tid, owner, incident_id)

    with pytest.raises(ValidationError):
        await decisions.reject(db, GitHosting(db, github, None), tid, owner, fix.id, "   ")
    assert fake.closed == []

    await decisions.reject(
        db,
        GitHosting(db, github, None),
        tid,
        owner,
        fix.id,
        "Le renommage doit passer par le contrat de données.",
    )

    assert fake.closed == [fix.pr_number]
    assert "contrat de données" in fake.comments[0]["body"]
    assert (await fix_of(db, tid, owner, incident_id)).status == "rejected"


async def test_uninstall_forgets_the_connection(db: Database, github: GitHubApp) -> None:
    created, incident_id = await submitted_fix(db, github)
    assert (
        await webhooks.handle(db, "installation", {"action": "deleted", "installation": {"id": 42}})
        == "uninstalled"
    )
    fix = await fix_of(db, created.tenant.id, created.owner.id, incident_id)
    assert (
        await webhooks.handle(
            db, "pull_request", pull_request_event(fix.pr_number, fix.branch, merged=True)
        )
        == "unknown_pull_request"
    )


async def test_validation_queue_shows_what_a_validator_needs(
    db: Database, github: GitHubApp
) -> None:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    fix = await fix_of(db, tid, owner, incident_id)

    queue = await validation.pending_fixes(db, tid, owner, can_decide=True)

    assert queue.total == 1 and queue.can_decide
    [item] = queue.items
    assert (item.fix_id, item.incident_id, item.pipeline_name) == (fix.id, incident_id, "Marts")
    assert (item.category, item.subcategory) == ("schema", "column_renamed")
    assert item.cause and "amount" in item.diff and item.pr_url == fix.pr_url
    assert item.test_passed is True
    assert {c["name"] for c in item.checks} >= {"reproduction", "corrected_model_runs"}
    assert item.risk is not None and item.risk["files"] == ["models/marts/fct_orders.sql"]
    assert queue.by_risk == {item.risk["level"]: 1}

    other = "high" if item.risk["level"] != "high" else "low"
    filtered = await validation.pending_fixes(db, tid, owner, can_decide=True, risk=other)  # type: ignore[arg-type]
    assert filtered.items == [] and filtered.total == 0
    elsewhere = await validation.pending_fixes(
        db, tid, owner, can_decide=True, pipeline_id=incident_id
    )
    assert elsewhere.items == []

    # Un autre tenant ne voit rien de cette file.
    stranger = await make_tenant(db)
    assert (
        await validation.pending_fixes(db, stranger.tenant.id, stranger.owner.id, can_decide=True)
    ).total == 0

    # Une fois décidé, le correctif quitte la file.
    await decisions.reject(db, GitHosting(db, github, None), tid, owner, fix.id, "Pas maintenant")
    assert (await validation.pending_fixes(db, tid, owner, can_decide=True)).items == []


async def test_decision_from_the_email_link_is_recorded_as_email(
    db: Database, github: GitHubApp, admin_url: str
) -> None:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    fix = await fix_of(db, tid, owner, incident_id)

    await decisions.approve(db, GitHosting(db, github, None), tid, owner, fix.id, channel="email")

    with psycopg.connect(admin_url) as conn:
        row = conn.execute(
            "select channel, actor_id from app.validations where fix_id = %s", (fix.id,)
        ).fetchone()
    assert row == ("email", owner)
    events = await audit.list_events(db, tid, owner)
    assert any(e.action == "fix.approved" and e.data["channel"] == "email" for e in events)


async def test_reminders_run_until_the_fix_is_decided(
    db: Database, github: GitHubApp, admin_url: str
) -> None:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    fix = await fix_of(db, tid, owner, incident_id)
    assert await validation.reminder_delay_hours(db, tid) == 24
    with psycopg.connect(admin_url) as conn:
        conn.execute(
            "update app.fixes set updated_at = now() - interval '25 hours' where id = %s",
            (fix.id,),
        )

    assert await validation.remind_pending(db, tid, incident_id, 1)
    event = (await audit.list_events(db, tid, owner))[-1]
    assert (event.action, event.object_id, event.data["hours"]) == (
        "fix.validation_reminder",
        str(fix.id),
        25,
    )

    await decisions.approve(db, GitHosting(db, github, None), tid, owner, fix.id)
    assert not await validation.remind_pending(db, tid, incident_id, 2)
