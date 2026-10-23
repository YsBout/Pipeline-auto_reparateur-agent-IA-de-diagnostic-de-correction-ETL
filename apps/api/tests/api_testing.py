import secrets
from collections.abc import Callable
from uuid import UUID

from fastapi.testclient import TestClient

JWT_SECRET = "secret-de-test-avec-au-moins-trente-deux-caracteres"

TokenFactory = Callable[..., tuple[str, UUID, str]]


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def create_tenant(client: TestClient, token: str) -> UUID:
    slug = f"t-{secrets.token_hex(4)}"
    response = client.post("/v1/tenants", json={"name": slug, "slug": slug}, headers=auth(token))
    assert response.status_code == 201, response.text
    return UUID(response.json()["tenant"]["id"])


def create_ingest_key(client: TestClient, token: str, tenant_id: UUID) -> str:
    account = client.post(
        f"/v1/tenants/{tenant_id}/service-accounts",
        json={"name": f"ingest-{secrets.token_hex(3)}", "permissions": ["events:ingest"]},
        headers=auth(token),
    )
    assert account.status_code == 201, account.text
    key = client.post(
        f"/v1/tenants/{tenant_id}/service-accounts/{account.json()['id']}/keys",
        json={"expires_in_days": 30},
        headers=auth(token),
    )
    assert key.status_code == 201, key.text
    return str(key.json()["key"])
