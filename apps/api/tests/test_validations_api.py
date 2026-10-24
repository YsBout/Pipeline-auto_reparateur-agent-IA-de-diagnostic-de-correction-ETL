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


def test_queue_access_follows_permissions(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    url = f"/v1/tenants/{tenant_id}/validations/pending"

    response = client.get(url, headers=auth(owner))
    assert response.status_code == 200, response.text
    assert response.json() == {"items": [], "total": 0, "by_risk": {}, "can_decide": True}

    reader, _, reader_email = make_token()
    _join(client, owner, tenant_id, reader, reader_email, "reader")
    assert client.get(url, headers=auth(reader)).json()["can_decide"] is False

    auditor, _, auditor_email = make_token()
    _join(client, owner, tenant_id, auditor, auditor_email, "auditor")
    assert client.get(url, headers=auth(auditor)).status_code == 403
    assert client.get(url, params={"risk": "énorme"}, headers=auth(owner)).status_code == 422

    stranger, _, _ = make_token()
    assert client.get(url, headers=auth(stranger)).status_code == 404


def test_feedback_requires_fixes_approve_and_a_decided_fix(
    client: TestClient, make_token: TokenFactory
) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    url = f"/v1/tenants/{tenant_id}/fixes/00000000-0000-0000-0000-000000000000/feedback"
    reader, _, reader_email = make_token()
    _join(client, owner, tenant_id, reader, reader_email, "reader")

    assert client.put(url, json={"verdict": "good"}, headers=auth(reader)).status_code == 403
    assert client.put(url, json={"verdict": "good"}, headers=auth(owner)).status_code == 409
    assert client.put(url, json={"verdict": "moyen"}, headers=auth(owner)).status_code == 422
