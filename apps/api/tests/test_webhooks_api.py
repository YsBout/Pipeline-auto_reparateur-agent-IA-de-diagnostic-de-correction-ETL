import base64
import os
from collections.abc import Iterator

import pytest
from api_testing import JWT_SECRET, TokenFactory, auth, create_ingest_key, create_tenant
from fastapi.testclient import TestClient

from autorepair_api.main import create_app
from autorepair_core import Settings
from autorepair_core.events import RecordingPublisher

URL = "https://hooks.client.example/autorepair"


def test_create_list_disable_delete(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    base = f"/v1/tenants/{tenant_id}/webhooks"

    events = client.get(f"{base}/events", headers=auth(owner)).json()
    assert "incident.opened" in events and "secret.written" not in events
    created = client.post(
        base, json={"name": "siem", "url": URL, "events": ["fix.submitted"]}, headers=auth(owner)
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["signing_secret"].startswith("whsec_")
    # Le secret n'est jamais réaffiché.
    [listed] = client.get(base, headers=auth(owner)).json()
    assert "signing_secret" not in listed and listed["events"] == ["fix.submitted"]

    paused = client.patch(f"{base}/{body['id']}", json={"enabled": False}, headers=auth(owner))
    assert paused.json()["enabled"] is False
    assert client.get(f"{base}/{body['id']}/deliveries", headers=auth(owner)).json() == []
    assert client.delete(f"{base}/{body['id']}", headers=auth(owner)).status_code == 204
    assert client.get(base, headers=auth(owner)).json() == []


def test_internal_urls_and_unknown_events_are_refused(
    client: TestClient, make_token: TokenFactory
) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    base = f"/v1/tenants/{tenant_id}/webhooks"
    for payload in [
        {"name": "a", "url": "http://hooks.client.example/x"},
        {"name": "b", "url": "https://169.254.169.254/latest/meta-data"},
        {"name": "c", "url": URL, "events": ["secret.written"]},
    ]:
        assert client.post(base, json=payload, headers=auth(owner)).status_code == 422


def test_validators_cannot_manage_webhooks(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    validator, _, email = make_token()
    invitation = client.post(
        f"/v1/tenants/{tenant_id}/invitations",
        json={"email": email, "role": "validator"},
        headers=auth(owner),
    ).json()
    client.post(
        "/v1/invitations/accept", json={"token": invitation["token"]}, headers=auth(validator)
    )
    response = client.get(f"/v1/tenants/{tenant_id}/webhooks", headers=auth(validator))
    assert response.status_code == 403


@pytest.fixture
def limited_client(app_url: str) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        database_url=app_url,
        supabase_jwt_secret=JWT_SECRET,
        secrets_master_key=base64.b64encode(os.urandom(32)).decode(),
        rate_limit_user_per_minute=4,
        rate_limit_key_per_minute=2,
        rate_limit_tenant_per_minute=0,
        # Fenêtre d'une heure : le test ne chevauche pas deux fenêtres.
        rate_limit_window_seconds=3600,
    )
    with TestClient(create_app(settings, RecordingPublisher())) as test_client:
        yield test_client


def test_too_many_requests_get_429(limited_client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(limited_client, owner)
    # Compte de service et clé : 2 requêtes de l'utilisateur sur ce tenant.
    key = create_ingest_key(limited_client, owner, tenant_id)
    url = f"/v1/tenants/{tenant_id}/pipelines"
    statuses = [limited_client.get(url, headers=auth(owner)).status_code for _ in range(3)]
    assert statuses == [200, 200, 429]
    refused = limited_client.get(url, headers=auth(owner))
    assert 1 <= int(refused.headers["Retry-After"]) <= 3600

    run = {"pipeline": {"external_id": "p"}, "run": {"external_id": "r"}}
    codes = [
        limited_client.post(
            "/v1/events/runs", json={**run, "run": {"external_id": f"r{i}"}}, headers=auth(key)
        ).status_code
        for i in range(3)
    ]
    assert 429 not in codes[:2] and codes[2] == 429
