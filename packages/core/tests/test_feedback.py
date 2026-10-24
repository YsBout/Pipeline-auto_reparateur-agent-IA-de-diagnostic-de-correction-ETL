"""Retour humain réinjecté dans le classement (F-30)."""

from uuid import UUID

import pytest
from agent_loop import MODEL, run, submitted_fix
from fake_github import FakeGitHub, private_key_pem

from autorepair_core import validation
from autorepair_core.agent import diagnosis, memory, repair, submit, verify
from autorepair_core.db import Database
from autorepair_core.fixes.service import list_fixes
from autorepair_core.git import decisions
from autorepair_core.git.connections import GitHubWorkspaces
from autorepair_core.git.github import GitHubApp
from autorepair_core.git.hosting import GitHosting
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.tenancy import audit
from autorepair_core.validation import FixNotSubmittedError, ValidationError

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


async def test_feedback_reorders_memory(db: Database, github: GitHubApp) -> None:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    [fix] = await list_fixes(db, tid, owner, incident_id)

    with pytest.raises(FixNotSubmittedError):
        await validation.record_feedback(db, tid, owner, fix.id, "good")
    await decisions.approve(db, GitHosting(db, github, None), tid, owner, fix.id)
    with pytest.raises(ValidationError):
        await validation.record_feedback(db, tid, owner, fix.id, "bad", "  ")

    # Le run suivant réussit : l'incident est résolu et entre en mémoire comme réparé.
    await run(db, tid, failed=False)
    async with db.tenant(tid) as conn:
        cur = await conn.execute(
            "select signature, category from app.incidents where id = %s", (incident_id,)
        )
        incident = await cur.fetchone()
        assert incident is not None
        found = await memory.recall(
            conn,
            signature=incident["signature"],
            category=incident["category"],
            subcategory="column_renamed",
        )
    assert [r.memory.fix["fix_id"] for r in found if r.memory.fix] == [str(fix.id)]

    await validation.record_feedback(db, tid, owner, fix.id, "good", "Exactement ce qu'il fallait.")
    [fix] = await list_fixes(db, tid, owner, incident_id)
    assert fix.feedback == "good"
    async with db.tenant(tid) as conn:
        [good] = await memory.recall(
            conn, signature="autre", category=incident["category"], subcategory="column_renamed"
        )
    # Même sous-catégorie (0,6), plus le bonus d'un avis favorable.
    assert good.score == pytest.approx(0.65) and good.memory.feedback == "good"

    # Un avis contraire remplace le précédent : le souvenir n'est plus proposé.
    await validation.record_feedback(db, tid, owner, fix.id, "bad", "A cassé un tableau de bord.")
    async with db.tenant(tid) as conn:
        assert (
            await memory.recall(
                conn,
                signature=incident["signature"],
                category=incident["category"],
                subcategory="column_renamed",
            )
            == []
        )
    actions = [e.action for e in await audit.list_events(db, tid, owner)]
    assert actions.count("fix.feedback") == 2


async def rejected_incident(db: Database, github: GitHubApp, tid: UUID, owner: UUID) -> float:
    """Nouvelle panne, correctif de la règle de renommage, rejeté. Renvoie sa confiance."""
    incident_id = (await run(db, tid)).incident_id
    assert incident_id is not None
    await diagnosis.qualify_incident(db, tid, incident_id)
    fixed = await repair.fix_step(db, tid, incident_id, GitHubWorkspaces(db, github))
    assert fixed.fix is not None
    await verify.test_step(db, tid, incident_id, LocalRunner(timeout=60))
    await submit.submit_step(db, tid, incident_id, submit.GitHubSubmitter(db, github))
    await decisions.reject(db, GitHosting(db, github, None), tid, owner, fixed.fix.id, "Non")
    return fixed.fix.confidence


async def test_a_disowned_rule_loses_confidence(db: Database, github: GitHubApp) -> None:
    created, incident_id = await submitted_fix(db, github)
    tid, owner = created.tenant.id, created.owner.id
    [first] = await list_fixes(db, tid, owner, incident_id)
    await decisions.reject(db, GitHosting(db, github, None), tid, owner, first.id, "Non")

    second = await rejected_incident(db, github, tid, owner)
    assert second == first.confidence  # un seul désaveu : rien ne change encore
    third = await rejected_incident(db, github, tid, owner)
    assert third == pytest.approx(round(first.confidence * repair.DISOWNED_RULE_FACTOR, 3))
