import base64
import json
import os
from collections.abc import Iterator
from typing import Any

import pytest
from api_testing import JWT_SECRET, TokenFactory, auth, create_tenant
from fastapi.testclient import TestClient

from autorepair_api.main import create_app
from autorepair_core import Settings
from autorepair_core.events import RecordingPublisher
from autorepair_core.llm.gateway import Completion
from autorepair_core.llm.profiles import Profile


class EchoClient:
    async def complete(
        self,
        profile: Profile,
        api_key: str | None,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
    ) -> Completion:
        assert api_key == "sk-cle-du-client-0001"
        nonce = json.loads(messages[1]["content"].split("\n", 1)[1].rsplit("\n", 1)[0])["nonce"]
        return Completion(json.dumps({"ok": True, "echo": nonce}), 12, 4, 0.0)


@pytest.fixture
def llm_client(app_url: str) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None, database_url=app_url, supabase_jwt_secret=JWT_SECRET,
        secrets_master_key=base64.b64encode(os.urandom(32)).decode(),
    )  # fmt: skip
    with TestClient(create_app(settings, RecordingPublisher(), llm_client=EchoClient())) as client:
        yield client


PROFILE = {
    "name": "principal",
    "provider": "openai",
    "model": "gpt-4o-mini",
    "api_key": "sk-cle-du-client-0001",
}


def test_profile_lifecycle(llm_client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(llm_client, owner)
    base = f"/v1/tenants/{tenant_id}/llm"

    created = llm_client.post(f"{base}/profiles", json=PROFILE, headers=auth(owner))
    assert created.status_code == 201, created.text
    profile = created.json()
    assert profile["has_secret"] is True and profile["enabled"] is False
    assert "sk-cle" not in created.text

    listed = llm_client.get(f"{base}/profiles", headers=auth(owner))
    assert "sk-cle" not in listed.text and listed.json()[0]["privacy_level"] == "masked"

    report = llm_client.post(f"{base}/profiles/{profile['id']}/verify", headers=auth(owner)).json()
    assert report["passed"] is True
    assert llm_client.get(f"{base}/profiles", headers=auth(owner)).json()[0]["enabled"] is True

    assigned = llm_client.put(
        f"{base}/assignments/qualification",
        json={"profile_ids": [profile["id"]]},
        headers=auth(owner),
    )
    assert assigned.status_code == 204
    chains = llm_client.get(f"{base}/assignments", headers=auth(owner)).json()
    assert chains == {"qualification": [profile["id"]]}
    assert llm_client.get(f"{base}/usage", headers=auth(owner)).json() == []

    raw = llm_client.post(
        f"{base}/profiles/{profile['id']}/confirm-raw-samples", headers=auth(owner)
    )
    assert raw.status_code == 204


def test_sensitive_actions_need_recent_authentication(
    llm_client: TestClient, make_token: TokenFactory
) -> None:
    owner, owner_id, email = make_token()
    tenant_id = create_tenant(llm_client, owner)
    stale, _, _ = make_token(owner_id, email, issued_ago=3600)
    base = f"/v1/tenants/{tenant_id}/llm"

    refused = llm_client.post(f"{base}/profiles", json=PROFILE, headers=auth(stale))
    assert refused.status_code == 401
    assert "insufficient_user_authentication" in refused.headers["www-authenticate"]
    profile = llm_client.post(f"{base}/profiles", json=PROFILE, headers=auth(owner)).json()
    assert (
        llm_client.put(
            f"{base}/profiles/{profile['id']}/key",
            json={"api_key": "sk-nouvelle-cle"},
            headers=auth(stale),
        ).status_code
        == 401
    )
    assert (
        llm_client.post(
            f"{base}/profiles/{profile['id']}/confirm-raw-samples", headers=auth(stale)
        ).status_code
        == 401
    )
    # Lire la configuration n'est pas sensible.
    assert llm_client.get(f"{base}/profiles", headers=auth(stale)).status_code == 200


def test_llm_configuration_requires_llm_manage(
    llm_client: TestClient, make_token: TokenFactory
) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(llm_client, owner)
    validator, _, email = make_token()
    invitation = llm_client.post(
        f"/v1/tenants/{tenant_id}/invitations",
        json={"email": email, "role": "validator"},
        headers=auth(owner),
    ).json()
    llm_client.post(
        "/v1/invitations/accept", json={"token": invitation["token"]}, headers=auth(validator)
    )
    assert (
        llm_client.post(
            f"/v1/tenants/{tenant_id}/llm/profiles", json=PROFILE, headers=auth(validator)
        ).status_code
        == 403
    )
    assert (
        llm_client.get(f"/v1/tenants/{tenant_id}/llm/usage", headers=auth(validator)).status_code
        == 200
    )


def test_raw_level_cannot_be_set_at_creation(
    llm_client: TestClient, make_token: TokenFactory
) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(llm_client, owner)
    response = llm_client.post(
        f"/v1/tenants/{tenant_id}/llm/profiles",
        json={**PROFILE, "privacy_level": "raw"},
        headers=auth(owner),
    )
    assert response.status_code == 422
    assert "administrateur" in response.json()["detail"]
