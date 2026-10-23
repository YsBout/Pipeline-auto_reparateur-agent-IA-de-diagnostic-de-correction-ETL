import csv
import io

from api_testing import TokenFactory, auth, create_tenant
from fastapi.testclient import TestClient


def test_audit_export(client: TestClient, make_token: TokenFactory) -> None:
    owner, owner_id, email = make_token()
    tenant_id = create_tenant(client, owner)
    base = f"/v1/tenants/{tenant_id}/audit-events/export"

    stale, _, _ = make_token(owner_id, email, issued_ago=3600)
    assert client.get(base, headers=auth(stale)).status_code == 401

    exported = client.get(base, headers=auth(owner))
    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert rows[0]["action"] == "tenant.created" and len(rows[0]["hash"]) == 64

    as_json = client.get(f"{base}?format=json", headers=auth(owner)).json()
    assert as_json["chain_intact"] is True
    # L'export précédent figure lui-même au journal.
    assert as_json["events"][-1]["action"] == "audit.exported"

    board = client.get(f"/v1/tenants/{tenant_id}/dashboard?days=7", headers=auth(owner))
    assert board.status_code == 200 and board.json()["days"] == 7


def test_export_requires_audit_export(client: TestClient, make_token: TokenFactory) -> None:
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
    assert (
        client.get(
            f"/v1/tenants/{tenant_id}/audit-events/export", headers=auth(validator)
        ).status_code
        == 403
    )
    assert (
        client.get(f"/v1/tenants/{tenant_id}/dashboard", headers=auth(validator)).status_code == 200
    )
