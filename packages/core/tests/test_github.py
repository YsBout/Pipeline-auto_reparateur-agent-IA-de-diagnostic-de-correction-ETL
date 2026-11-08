# ruff: noqa: E501
import secrets
from uuid import uuid4

import pytest
from core_factories import make_tenant
from fake_github import FakeGitHub, private_key_pem

from autorepair_core import pipelines
from autorepair_core.agent import diagnosis, repair, submit, verify
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import RunEvent
from autorepair_core.fixes.service import list_fixes
from autorepair_core.git import connections
from autorepair_core.git.connections import GitHubWorkspaces, InstallationRejectedError
from autorepair_core.git.github import GitHubApp, GitHubError, check_repository
from autorepair_core.git.hosting import GitHosting
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

SECRET = "secret-de-signature-des-retours"
MODEL = "{{ config(materialized='table') }}\nselect\n    order_id,\n    amount_eur\nfrom {{ ref('stg_orders') }}\n"
REPO_FILES: dict[str, str | bytes] = {
    "dbt_project.yml": "name: shop\n",
    "models/marts/fct_orders.sql": MODEL,
    ".github/workflows/ci.yml": "on: push\n",
    "data/huge.sql": "x" * 600_000,
    "logo.png": b"\x89PNG",
}
LOGS = "\n".join(
    [
        "12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)",
        '  column "amount_eur" does not exist',
        '  HINT:  Perhaps you meant to reference the column "stg_orders.amount".',
    ]
)
KEY = private_key_pem()


@pytest.fixture
def fake() -> FakeGitHub:
    return FakeGitHub(REPO_FILES)


@pytest.fixture
async def github(fake: FakeGitHub) -> GitHubApp:
    app = GitHubApp(
        app_id="123",
        private_key=KEY,
        client_id="cid",
        client_secret="csecret",
        api_url="https://api.github.test",
        web_url="https://github.test",
        transport=fake.transport(),
    )
    yield app  # type: ignore[misc]
    await app.close()


def test_state_is_bound_to_tenant_user_and_time() -> None:
    tenant, user = uuid4(), uuid4()
    state = connections.sign_state(SECRET, tenant, user, now=1_000)
    assert connections.verify_state(SECRET, state, user, now=1_100) == tenant
    for secret, who, when in [
        ("autre", user, 1_100),
        (SECRET, uuid4(), 1_100),
        (SECRET, user, 99_999),
    ]:
        with pytest.raises(InstallationRejectedError):
            connections.verify_state(secret, state, who, now=when)
    with pytest.raises(InstallationRejectedError):
        connections.verify_state(SECRET, state[:-2] + "xx", user, now=1_100)


@pytest.mark.parametrize("name", ["acme", "acme/shop/x", "../etc", "acme/..", "ac me/shop"])
def test_repository_names_are_checked(name: str) -> None:
    with pytest.raises(GitHubError):
        check_repository(name)


async def test_installation_is_attached_only_if_user_has_access(
    db: Database, github: GitHubApp, fake: FakeGitHub
) -> None:
    created = await make_tenant(db)
    state = connections.sign_state(SECRET, created.tenant.id, created.owner.id)

    with pytest.raises(InstallationRejectedError):
        await connections.connect_installation(
            db,
            github,
            signing_secret=SECRET,
            user_id=created.owner.id,
            state=state,
            installation_id=42,
            code="mauvais-code",
        )
    fake.user_installations = [99]
    with pytest.raises(InstallationRejectedError):
        await connections.connect_installation(
            db,
            github,
            signing_secret=SECRET,
            user_id=created.owner.id,
            state=state,
            installation_id=42,
            code="bon-code",
        )

    fake.user_installations = [42]
    tenant_id = await connections.connect_installation(
        db,
        github,
        signing_secret=SECRET,
        user_id=created.owner.id,
        state=state,
        installation_id=42,
        code="bon-code",
    )
    assert tenant_id == created.tenant.id
    events = await audit.list_events(db, created.tenant.id, created.owner.id)
    assert (events[-1].action, events[-1].data) == (
        "git.connected",
        {"installation_id": 42, "account": "acme"},
    )


async def test_full_loop_from_failure_to_pull_request(
    db: Database, github: GitHubApp, fake: FakeGitHub
) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    await connections.connect_installation(
        db,
        github,
        signing_secret=SECRET,
        user_id=owner,
        state=connections.sign_state(SECRET, tid, owner),
        installation_id=42,
        code="bon-code",
    )
    await pipelines.create_pipeline(
        db,
        tid,
        Actor(type="user", id=owner),
        name="Marts",
        orchestrator="dbt",
        external_id="marts",
        repository="acme/shop",
    )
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

    await diagnosis.qualify_incident(db, tid, incident_id)
    fixed = await repair.fix_step(db, tid, incident_id, GitHubWorkspaces(db, github))
    assert fixed.outcome == "proposed"
    # Jeton limité au seul dépôt du pipeline, permissions minimales.
    assert fake.token_requests[0] == {
        "repositories": ["shop"],
        "permissions": {"contents": "write", "pull_requests": "write"},
    }
    tested = await verify.test_step(db, tid, incident_id, LocalRunner(timeout=60))
    assert tested.outcome == "passed"

    result = await submit.submit_step(db, tid, incident_id, GitHosting(db, github))

    assert result.outcome == "submitted"
    assert result.pr_url == "https://github.com/acme/shop/pull/7"
    [tree] = fake.trees
    assert tree["base_tree"] == "base-tree"
    [entry] = tree["tree"]
    assert entry["path"] == "models/marts/fct_orders.sql"
    assert "    amount as amount_eur\n" in entry["content"]
    assert fake.commits[0]["parents"] == ["base-sha"]
    assert fake.refs[0]["ref"] == f"refs/heads/autorepair/incident-{str(incident_id)[:8]}-1"
    [pull] = fake.pulls
    assert pull["base"] == "main" and pull["head"].startswith("autorepair/incident-")
    assert "renommée en stg_orders.amount" in pull["body"]
    assert "| Modèle corrigé exécuté sans erreur | ✅ |" in pull["body"]
    assert "Rien n'a été appliqué" in pull["body"]

    [fix] = await list_fixes(db, tid, owner, incident_id)
    assert (fix.status, fix.pr_number, fix.branch) == (
        "submitted",
        7,
        fake.refs[0]["ref"].removeprefix("refs/heads/"),
    )
    assert fix.risk is not None and fix.risk["files"] == ["models/marts/fct_orders.sql"]
    [incident] = await detection.list_incidents(db, tid, owner)
    assert incident.status == "awaiting_validation"

    again = await submit.submit_step(db, tid, incident_id, GitHosting(db, github))
    assert again.outcome == "already_handled" and len(fake.pulls) == 1


async def test_workspace_skips_hidden_large_and_binary_files(
    db: Database, github: GitHubApp
) -> None:
    workspace = await github.workspace("repo-token", "acme/shop")
    assert list(workspace.paths()) == ["dbt_project.yml", "models/marts/fct_orders.sql"]
    assert (workspace.branch, workspace.revision) == ("main", "base-sha")


async def test_failed_test_is_never_submitted(
    db: Database, github: GitHubApp, fake: FakeGitHub
) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id
    event = RunEvent.model_validate(
        {
            "pipeline": {"external_id": "marts", "orchestrator": "dbt"},
            "run": {"external_id": "r1"},
            "logs": LOGS,
            "samples": {"stg_orders": {"columns": ["order_id", "montant"], "rows": [[1, 1.0]]}},
        }
    )
    incident_id = (await detection.ingest_run(db, tid, Actor(type="system"), event)).incident_id
    assert incident_id is not None
    await diagnosis.qualify_incident(db, tid, incident_id)

    class Repo:
        async def load(self, tenant_id, pipeline):  # type: ignore[no-untyped-def]
            return await github.workspace("repo-token", "acme/shop")

    await repair.fix_step(db, tid, incident_id, Repo())
    assert (
        await verify.test_step(db, tid, incident_id, LocalRunner(timeout=60))
    ).outcome == "failed"

    result = await submit.submit_step(db, tid, incident_id, GitHosting(db, github))
    assert result.outcome == "not_tested"
    assert fake.pulls == []


def test_risk_levels() -> None:
    passed = [
        {"name": "corrected_model_runs", "passed": True},
        {"name": "output_schema", "passed": True},
        {"name": "no_regression", "passed": True},
    ]
    one_file = [{"path": "a.sql", "before": "x"}]
    assert (
        submit.assess_risk(
            diagnosis_confidence=0.9, fix_confidence=0.85, checks=passed, changes=one_file
        ).level
        == "low"
    )
    unknown = [*passed[:2], {"name": "no_regression", "passed": None}]
    medium = submit.assess_risk(
        diagnosis_confidence=0.9, fix_confidence=0.85, checks=unknown, changes=one_file
    )
    assert medium.level == "medium" and medium.confidence == pytest.approx(0.765)
    many = [{"path": f"{i}.sql", "before": "x"} for i in range(4)]
    assert (
        submit.assess_risk(
            diagnosis_confidence=0.9, fix_confidence=0.9, checks=passed, changes=many
        ).level
        == "high"
    )


async def test_repository_name_case_is_resolved_by_the_installation(
    github: GitHubApp, fake: FakeGitHub
) -> None:
    """Le pipeline dit « acme/Shop », le dépôt s'appelle « shop » : GitHub refuse le jeton
    (422) ; le nom exact est retrouvé parmi les dépôts de l'installation."""
    assert await github.repository_token(42, "acme/Shop") == "repo-token"
    assert [r.get("repositories") for r in fake.token_requests] == [["Shop"], None, ["shop"]]


async def test_a_repository_outside_the_installation_is_named(github: GitHubApp) -> None:
    with pytest.raises(GitHubError, match=r"pas installée sur le dépôt « acme/autre ».*shop"):
        await github.repository_token(42, "acme/autre")


async def test_connected_repositories_are_listed_and_the_connection_removed(
    db: Database, github: GitHubApp, fake: FakeGitHub
) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    actor = Actor(type="user", id=owner)
    await connections.connect_installation(
        db, github, signing_secret=SECRET, user_id=owner,
        state=connections.sign_state(SECRET, tid, owner), installation_id=42, code="bon-code",
    )  # fmt: skip
    fake.repositories = ["shop", "entrepot"]

    [listed] = await connections.list_connections(db, tid, owner, github)
    assert (listed.account_login, listed.installation_id) == ("acme", 42)
    assert listed.repositories == ["acme/shop", "acme/entrepot"]
    # Sans App configurée, la connexion s'affiche sans ses dépôts.
    assert (await connections.list_connections(db, tid, owner))[0].repositories is None

    await connections.disconnect(db, tid, actor, "github")
    assert await connections.list_connections(db, tid, owner, github) == []
    assert (await audit.list_events(db, tid, owner))[-1].action == "git.disconnected"
    with pytest.raises(connections.GitConnectionNotFoundError):
        await connections.disconnect(db, tid, actor, "github")
