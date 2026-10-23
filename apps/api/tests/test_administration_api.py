import json

from api_testing import TokenFactory, auth, create_tenant
from fastapi.testclient import TestClient


def _join(
    client: TestClient, owner: str, tenant_id: object, token: str, email: str, role: str
) -> None:
    invitation = client.post(
        f"/v1/tenants/{tenant_id}/invitations",
        json={"email": email, "role": role},
        headers=auth(owner),
    ).json()
    client.post("/v1/invitations/accept", json={"token": invitation["token"]}, headers=auth(token))


def test_policy_needs_policies_manage_and_recent_auth(
    client: TestClient, make_token: TokenFactory
) -> None:
    owner, owner_id, owner_email = make_token()
    tenant_id = create_tenant(client, owner)
    url = f"/v1/tenants/{tenant_id}/policy"

    assert client.get(url, headers=auth(owner)).json()["max_changed_files"] == 10
    body = {
        "min_fix_confidence": 0.7,
        "sensitive_columns": ["iban_client"],
        "runs_retention_days": 30,
    }
    updated = client.put(url, json=body, headers=auth(owner))
    assert updated.status_code == 200, updated.text
    assert updated.json()["runs_retention_days"] == 30
    assert (
        client.put(url, json={"runs_retention_days": 365}, headers=auth(owner)).status_code == 422
    )
    stale, _, _ = make_token(owner_id, owner_email, issued_ago=3600)
    assert client.put(url, json=body, headers=auth(stale)).status_code == 401

    reader, _, reader_email = make_token()
    _join(client, owner, tenant_id, reader, reader_email, "reader")
    assert client.get(url, headers=auth(reader)).status_code == 403


def test_export_is_owner_only(client: TestClient, make_token: TokenFactory) -> None:
    owner, owner_id, owner_email = make_token()
    tenant_id = create_tenant(client, owner)
    url = f"/v1/tenants/{tenant_id}/data-export"

    response = client.get(url, headers=auth(owner))
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    lines = [json.loads(line) for line in response.text.splitlines()]
    assert lines[0]["tenant_id"] == str(tenant_id)
    assert {"tenants", "roles", "memberships", "audit_events"} <= {
        line.get("table") for line in lines
    }

    admin, _, admin_email = make_token()
    _join(client, owner, tenant_id, admin, admin_email, "admin")
    assert client.get(url, headers=auth(admin)).status_code == 403
    stale, _, _ = make_token(owner_id, owner_email, issued_ago=3600)
    assert client.get(url, headers=auth(stale)).status_code == 401


def test_deletion_request_and_cancel(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    slug = client.get(f"/v1/tenants/{tenant_id}", headers=auth(owner)).json()["tenant"]["slug"]
    url = f"/v1/tenants/{tenant_id}/deletion"

    assert client.post(url, json={"confirm_slug": "autre"}, headers=auth(owner)).status_code == 409
    scheduled = client.post(url, json={"confirm_slug": slug}, headers=auth(owner))
    assert scheduled.status_code == 202, scheduled.text
    assert scheduled.json()["scheduled_for"]
    tenant = client.get(f"/v1/tenants/{tenant_id}", headers=auth(owner)).json()["tenant"]
    assert tenant["agent_paused"] and tenant["deletion_scheduled_for"]
    assert client.delete(url, headers=auth(owner)).status_code == 204
    assert client.delete(url, headers=auth(owner)).status_code == 409

    admin, _, admin_email = make_token()
    _join(client, owner, tenant_id, admin, admin_email, "admin")
    assert client.post(url, json={"confirm_slug": slug}, headers=auth(admin)).status_code == 403
