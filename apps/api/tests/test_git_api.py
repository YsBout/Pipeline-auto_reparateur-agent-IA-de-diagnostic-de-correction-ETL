import base64
import hashlib
import hmac
import json
import os
from collections.abc import Iterator
from urllib.parse import parse_qs, urlparse

import pytest
from api_testing import JWT_SECRET, TokenFactory, auth, create_tenant
from fake_github import FakeGitHub, private_key_pem
from fastapi.testclient import TestClient

from autorepair_api.main import create_app
from autorepair_core import Settings
from autorepair_core.db import Database
from autorepair_core.events import RecordingPublisher
from autorepair_core.git.github import GitHubApp


@pytest.fixture
def fake() -> FakeGitHub:
    return FakeGitHub({"dbt_project.yml": "name: shop\n"})


@pytest.fixture
def git_client(app_url: str, fake: FakeGitHub) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        database_url=app_url,
        supabase_jwt_secret=JWT_SECRET,
        github_app_slug="autorepair-test",
        app_signing_secret="secret-de-signature-des-retours",
        github_url="https://github.test",
        github_webhook_secret="secret-du-webhook",
    )
    github = GitHubApp(
        app_id="123", private_key=private_key_pem(), client_id="cid", client_secret="cs",
        api_url="https://api.github.test", web_url="https://github.test",
        transport=fake.transport(),
    )  # fmt: skip
    with TestClient(create_app(settings, RecordingPublisher(), github)) as client:
        yield client


def test_not_configured(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    response = client.get(f"/v1/tenants/{tenant_id}/git/github/install-url", headers=auth(owner))
    assert response.status_code == 503


def test_install_then_callback(
    git_client: TestClient, make_token: TokenFactory, fake: FakeGitHub
) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(git_client, owner)

    url = git_client.get(
        f"/v1/tenants/{tenant_id}/git/github/install-url", headers=auth(owner)
    ).json()["url"]
    assert url.startswith("https://github.test/apps/autorepair-test/installations/new?state=")
    state = parse_qs(urlparse(url).query)["state"][0]

    callback = {"installation_id": 42, "code": "bon-code", "state": state}
    stranger, _, _ = make_token()
    assert (
        git_client.post(
            "/v1/git/github/callback", json=callback, headers=auth(stranger)
        ).status_code
        == 403
    )
    assert (
        git_client.post(
            "/v1/git/github/callback", json={**callback, "code": "faux"}, headers=auth(owner)
        ).status_code
        == 403
    )

    response = git_client.post("/v1/git/github/callback", json=callback, headers=auth(owner))
    assert response.status_code == 200, response.text
    assert response.json() == {"tenant_id": str(tenant_id)}


def test_install_url_requires_connectors_manage(
    git_client: TestClient, make_token: TokenFactory
) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(git_client, owner)
    reader, _, email = make_token()
    invitation = git_client.post(
        f"/v1/tenants/{tenant_id}/invitations", json={"email": email, "role": "reader"},
        headers=auth(owner),
    ).json()  # fmt: skip
    git_client.post(
        "/v1/invitations/accept", json={"token": invitation["token"]}, headers=auth(reader)
    )
    response = git_client.get(
        f"/v1/tenants/{tenant_id}/git/github/install-url", headers=auth(reader)
    )
    assert response.status_code == 403


def test_webhook_requires_valid_signature(git_client: TestClient) -> None:
    body = json.dumps({"action": "opened"}).encode()
    headers = {"X-GitHub-Event": "pull_request", "content-type": "application/json"}
    assert git_client.post("/v1/webhooks/github", content=body, headers=headers).status_code == 401
    signature = "sha256=" + hmac.new(b"secret-du-webhook", body, hashlib.sha256).hexdigest()
    response = git_client.post(
        "/v1/webhooks/github", content=body, headers={**headers, "X-Hub-Signature-256": signature}
    )
    assert response.status_code == 202
    assert response.json() == {"result": "ignored"}


def test_decisions_require_fixes_approve_and_a_submitted_fix(
    git_client: TestClient, make_token: TokenFactory
) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(git_client, owner)
    reader, _, email = make_token()
    invitation = git_client.post(
        f"/v1/tenants/{tenant_id}/invitations", json={"email": email, "role": "reader"},
        headers=auth(owner),
    ).json()  # fmt: skip
    git_client.post(
        "/v1/invitations/accept", json={"token": invitation["token"]}, headers=auth(reader)
    )
    unknown = "00000000-0000-0000-0000-000000000000"

    assert (
        git_client.post(
            f"/v1/tenants/{tenant_id}/fixes/{unknown}/approve", headers=auth(reader)
        ).status_code
        == 403
    )
    assert (
        git_client.post(
            f"/v1/tenants/{tenant_id}/fixes/{unknown}/approve", headers=auth(owner)
        ).status_code
        == 409
    )
    assert (
        git_client.post(
            f"/v1/tenants/{tenant_id}/fixes/{unknown}/reject",
            json={"comment": ""},
            headers=auth(owner),
        ).status_code
        == 422
    )


def test_gitlab_connection_and_webhook(app_url: str, make_token: TokenFactory) -> None:
    from fake_gitlab import FakeGitLab

    from autorepair_core.git.gitlab import GitLabClient

    fake_gitlab = FakeGitLab({"dbt_project.yml": "name: shop\n"}, token="glpat-projet-0000000000")
    settings = Settings(
        _env_file=None,
        database_url=app_url,
        supabase_jwt_secret=JWT_SECRET,
        secrets_master_key=base64.b64encode(os.urandom(32)).decode(),
    )
    app = create_app(
        settings,
        RecordingPublisher(),
        gitlab=lambda base_url, token: GitLabClient(base_url, token, fake_gitlab.transport()),
    )
    with TestClient(app) as client:
        owner, _, _ = make_token()
        tenant_id = create_tenant(client, owner)
        path = f"/v1/tenants/{tenant_id}/git/gitlab"
        body = {"base_url": "https://gitlab.test", "token": "glpat-projet-0000000000"}

        refused = client.put(
            path, json={**body, "token": "glpat-autre-000000"}, headers=auth(owner)
        )
        assert refused.status_code == 422
        connected = client.put(path, json=body, headers=auth(owner))
        assert connected.status_code == 200, connected.text
        webhook_token = connected.json()["webhook_token"]
        listed = client.get(f"/v1/tenants/{tenant_id}/git/connections", headers=auth(owner))
        assert [c["provider"] for c in listed.json()] == ["gitlab"]
        assert "token" not in listed.text

        hook = {"object_attributes": {"action": "open", "iid": 1}}
        headers = {"X-Gitlab-Event": "Merge Request Hook"}
        assert client.post("/v1/webhooks/gitlab", json=hook, headers=headers).status_code == 401
        assert (
            client.post(
                "/v1/webhooks/gitlab", json=hook, headers={**headers, "X-Gitlab-Token": "faux"}
            ).status_code
            == 401
        )
        accepted = client.post(
            "/v1/webhooks/gitlab", json=hook, headers={**headers, "X-Gitlab-Token": webhook_token}
        )
        assert accepted.status_code == 202 and accepted.json() == {"result": "ignored"}

        assert client.delete(path, headers=auth(owner)).status_code == 204
        assert client.delete(path, headers=auth(owner)).status_code == 404


def test_bitbucket_connection_and_signed_webhook(app_url: str, make_token: TokenFactory) -> None:
    from fake_bitbucket import FakeBitbucket

    from autorepair_core.git.bitbucket import BitbucketClient

    token = "bitbucket-depot-0000000000"
    fake_bitbucket = FakeBitbucket({"dbt_project.yml": "name: shop\n"}, token=token)
    settings = Settings(
        _env_file=None,
        database_url=app_url,
        supabase_jwt_secret=JWT_SECRET,
        secrets_master_key=base64.b64encode(os.urandom(32)).decode(),
    )
    app = create_app(
        settings,
        RecordingPublisher(),
        bitbucket=lambda value: BitbucketClient(value, fake_bitbucket.transport()),
    )
    with TestClient(app) as client:
        owner, _, _ = make_token()
        tenant_id = create_tenant(client, owner)
        path = f"/v1/tenants/{tenant_id}/git/bitbucket"

        refused = client.put(
            path, json={"workspace": "acme", "token": "faux-jeton-000"}, headers=auth(owner)
        )
        assert refused.status_code == 422
        connected = client.put(
            path, json={"workspace": "acme", "token": token}, headers=auth(owner)
        )
        assert connected.status_code == 200, connected.text
        secret = connected.json()["webhook_token"]
        listed = client.get(f"/v1/tenants/{tenant_id}/git/connections", headers=auth(owner))
        assert [c["provider"] for c in listed.json()] == ["bitbucket"]
        assert token not in listed.text

        hook = json.dumps({"pullrequest": {"id": 1}}).encode()
        url = f"/v1/webhooks/bitbucket/{tenant_id}"
        headers = {"X-Event-Key": "pullrequest:created", "Content-Type": "application/json"}
        assert client.post(url, content=hook, headers=headers).status_code == 401
        forged = {**headers, "X-Hub-Signature": "sha256=" + "0" * 64}
        assert client.post(url, content=hook, headers=forged).status_code == 401
        signature = "sha256=" + hmac.new(secret.encode(), hook, hashlib.sha256).hexdigest()
        accepted = client.post(url, content=hook, headers={**headers, "X-Hub-Signature": signature})
        assert accepted.status_code == 202 and accepted.json() == {"result": "ignored"}

        assert client.delete(path, headers=auth(owner)).status_code == 204
        assert (
            client.post(
                url, content=hook, headers={**headers, "X-Hub-Signature": signature}
            ).status_code
            == 401
        )


async def test_approval_outcome_and_four_eyes_refusal(
    git_client: TestClient, make_token: TokenFactory, fake: FakeGitHub, db: Database
) -> None:
    from agent_loop import MODEL, submitted_fix

    from autorepair_core import administration
    from autorepair_core.fixes.service import list_fixes
    from autorepair_core.tenancy import audit
    from autorepair_core.tenancy.models import Actor

    fake.files["models/marts/fct_orders.sql"] = MODEL
    github = GitHubApp(
        app_id="123", private_key=private_key_pem(), client_id="cid", client_secret="cs",
        api_url="https://api.github.test", web_url="https://github.test",
        transport=fake.transport(),
    )  # fmt: skip
    created, incident_id = await submitted_fix(db, github)
    await github.close()
    tid, owner = created.tenant.id, created.owner
    async with db.tenant(tid, owner.id) as conn:
        await audit.record(
            conn, Actor(type="user", id=owner.id), "incident.opened", "incident", incident_id
        )
    await administration.update_policy(
        db, tid, Actor(type="user", id=owner.id), administration.Policy(four_eyes=True)
    )
    [fix] = await list_fixes(db, tid, owner.id, incident_id)
    token, _, _ = make_token(owner.id, owner.email)
    url = f"/v1/tenants/{tid}/fixes/{fix.id}/approve"

    refused = git_client.post(url, headers=auth(token))
    assert refused.status_code == 403 and "quatre yeux" in refused.json()["detail"]

    await administration.update_policy(
        db, tid, Actor(type="user", id=owner.id), administration.Policy()
    )
    approved = git_client.post(url, headers=auth(token))
    assert approved.status_code == 200, approved.text
    assert approved.json() == {"outcome": "approved"}
