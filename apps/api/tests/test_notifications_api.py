from api_testing import TokenFactory, auth, create_tenant
from fastapi.testclient import TestClient


def test_channels(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    base = f"/v1/tenants/{tenant_id}/notification-channels"
    slack = {
        "kind": "slack",
        "name": "data",
        "slack_webhook_url": "https://hooks.slack.com/services/T/B/secret-du-webhook",
    }
    created = client.post(base, json=slack, headers=auth(owner))
    assert created.status_code == 201 and "secret-du-webhook" not in created.text
    missing = client.post(base, json={"kind": "email", "name": "vide"}, headers=auth(owner))
    assert missing.status_code == 422
    assert [c["name"] for c in client.get(base, headers=auth(owner)).json()] == ["data"]
    assert client.delete(f"{base}/{created.json()['id']}", headers=auth(owner)).status_code == 204
