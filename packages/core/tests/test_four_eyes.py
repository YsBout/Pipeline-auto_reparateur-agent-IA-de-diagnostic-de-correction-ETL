"""Double validation et politique « quatre yeux » (F-24, chapitre 2)."""

from typing import Any
from uuid import UUID

import pytest
from agent_loop import MODEL, submitted_fix
from core_factories import make_user
from fake_github import FakeGitHub, private_key_pem

from autorepair_core import administration, validation
from autorepair_core.db import Database
from autorepair_core.fixes.service import list_fixes
from autorepair_core.git import decisions, webhooks
from autorepair_core.git.github import GitHubApp
from autorepair_core.git.hosting import GitHosting
from autorepair_core.tenancy import audit, service
from autorepair_core.tenancy.models import Actor
from autorepair_core.validation import AlreadyApprovedError, FourEyesError

KEY = private_key_pem()


@pytest.fixture
def fake() -> FakeGitHub:
    return FakeGitHub({"dbt_project.yml": "name: shop\n", "models/marts/fct_orders.sql": MODEL})


@pytest.fixture
async def github(fake: FakeGitHub) -> GitHubApp:
    app = GitHubApp(
        app_id="123", private_key=KEY, client_id="cid", client_secret="cs",
        api_url="https://api.github.test", web_url="https://github.test",
        transport=fake.transport(),
    )  # fmt: skip
    yield app  # type: ignore[misc]
    await app.close()


async def validator(db: Database, tenant_id: UUID, owner: UUID) -> UUID:
    user = await make_user(db)
    _, token = await service.create_invitation(db, tenant_id, owner, user.email, "validator")
    await service.accept_invitation(db, user.id, token)
    return user.id


async def high_risk_fix(
    db: Database, github: GitHubApp, *, dual_from: str | None = "high"
) -> tuple[UUID, UUID, Any]:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    if dual_from is not None:
        # Un seul validateur par défaut : le tenant active ici la double validation.
        await administration.update_policy(
            db, tid, Actor(type="user", id=owner),
            administration.Policy(dual_approval_risk=dual_from),  # type: ignore[arg-type]
        )  # fmt: skip
    async with db.tenant(tid) as conn:
        await conn.execute(
            "update app.fixes set risk = jsonb_set(risk, '{level}', '\"high\"') "
            "where incident_id = %s",
            (incident_id,),
        )
    [fix] = await list_fixes(db, tid, owner, incident_id)
    return tid, owner, fix


async def test_high_risk_fix_needs_two_distinct_validators(
    db: Database, github: GitHubApp, fake: FakeGitHub
) -> None:
    tid, owner, fix = await high_risk_fix(db, github)
    second = await validator(db, tid, owner)
    hosting = GitHosting(db, github)

    assert await decisions.approve(db, hosting, tid, owner, fix.id) == "awaiting_second_approval"
    assert fake.merges == []
    with pytest.raises(AlreadyApprovedError):
        await decisions.approve(db, hosting, tid, owner, fix.id)

    queue = await validation.pending_fixes(db, tid, owner, can_decide=True)
    [item] = queue.items
    assert item.required_approvals == 2 and item.approval_blocked == "already_approved"
    assert [a.actor_id for a in item.approvals] == [owner]
    other_view = await validation.pending_fixes(db, tid, second, can_decide=True)
    assert other_view.items[0].approval_blocked is None

    assert await decisions.approve(db, hosting, tid, second, fix.id) == "approved"
    assert len(fake.merges) == 1
    [fix] = await list_fixes(db, tid, owner, fix.incident_id)
    assert fix.status == "applied"
    actions = [e.action for e in await audit.list_events(db, tid, owner)]
    assert actions.count("fix.approval_recorded") == 1 and "fix.approved" in actions


async def test_a_rejection_needs_no_second_validator(
    db: Database, github: GitHubApp, fake: FakeGitHub
) -> None:
    tid, owner, fix = await high_risk_fix(db, github)
    await decisions.reject(db, GitHosting(db, github), tid, owner, fix.id, "Pas ainsi")
    assert fake.closed and (await list_fixes(db, tid, owner, fix.incident_id))[0].status == (
        "rejected"
    )


async def test_policy_can_lower_or_disable_dual_approval(
    db: Database, github: GitHubApp, fake: FakeGitHub
) -> None:
    tid, owner, fix = await high_risk_fix(db, github)
    actor = Actor(type="user", id=owner)
    await administration.update_policy(
        db, tid, actor, administration.Policy(dual_approval_risk=None)
    )
    assert await decisions.approve(db, GitHosting(db, github), tid, owner, fix.id) == ("approved")


async def test_four_eyes_forbids_the_author_of_the_incident(
    db: Database, github: GitHubApp, fake: FakeGitHub
) -> None:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    author = await validator(db, tid, owner)
    # Incident signalé par une personne (webhook appelé avec son jeton), pas par l'agent.
    async with db.tenant(tid, author) as conn:
        await audit.record(
            conn, Actor(type="user", id=author), "incident.opened", "incident", incident_id
        )
    await administration.update_policy(
        db, tid, Actor(type="user", id=owner), administration.Policy(four_eyes=True)
    )
    [fix] = await list_fixes(db, tid, owner, incident_id)
    hosting = GitHosting(db, github)

    with pytest.raises(FourEyesError):
        await decisions.approve(db, hosting, tid, author, fix.id)
    assert fake.merges == []
    queue = await validation.pending_fixes(db, tid, author, can_decide=True)
    assert queue.items[0].approval_blocked == "four_eyes"
    assert await decisions.approve(db, hosting, tid, owner, fix.id) == "approved"


async def test_merge_in_github_without_the_required_approvals_is_flagged(
    db: Database, github: GitHubApp
) -> None:
    tid, owner, fix = await high_risk_fix(db, github)
    event = {
        "action": "closed",
        "installation": {"id": 42},
        "repository": {"full_name": "acme/shop"},
        "sender": {"login": "ada"},
        "pull_request": {
            "number": fix.pr_number,
            "merged": True,
            "head": {"ref": fix.branch},
            "merged_by": {"login": "ada"},
        },
    }
    assert await webhooks.handle(db, "pull_request", event) == "approved"
    events = await audit.list_events(db, tid, owner)
    [bypass] = [e for e in events if e.action == "fix.approval_policy_bypassed"]
    assert bypass.data == {"channel": "github", "login": "ada", "approvals": 0, "required": 2}


async def test_one_validator_is_enough_by_default(
    db: Database, github: GitHubApp, fake: FakeGitHub
) -> None:
    tid, owner, fix = await high_risk_fix(db, github, dual_from=None)
    assert administration.Policy().dual_approval_risk is None
    assert await decisions.approve(db, GitHosting(db, github), tid, owner, fix.id) == "approved"
    assert len(fake.merges) == 1
