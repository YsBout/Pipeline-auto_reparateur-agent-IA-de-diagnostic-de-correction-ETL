import asyncio
from uuid import UUID

from api_testing import TokenFactory, auth, create_ingest_key, create_tenant
from fastapi.testclient import TestClient

from autorepair_core.agent import diagnosis
from autorepair_core.db import Database
from autorepair_core.events import INCIDENT_OPENED, RecordingPublisher

FAILED_RUN = {
    "pipeline": {"external_id": "orders_daily", "orchestrator": "airflow"},
    "run": {"external_id": "manual__2026-10-23", "task_id": "load_orders"},
    "logs": "\n".join(
        ["Traceback (most recent call last):", '  File "dag.py", line 3', "KeyError: 'client_id'"]
    ),
}


def test_webhook_opens_incident_and_publishes(
    client: TestClient, make_token: TokenFactory, publisher: RecordingPublisher
) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    key = create_ingest_key(client, owner, tenant_id)

    response = client.post("/v1/events/runs", json=FAILED_RUN, headers=auth(key))

    assert response.status_code == 202, response.text
    body = response.json()
    assert body["incident_created"] is True
    assert publisher.events == [
        (INCIDENT_OPENED, {"tenant_id": str(tenant_id), "incident_id": body["incident_id"]})
    ]

    again = client.post("/v1/events/runs", json=FAILED_RUN, headers=auth(key))
    assert again.json()["duplicate_run"] is True
    assert len(publisher.events) == 1

    incidents = client.get(f"/v1/tenants/{tenant_id}/incidents", headers=auth(owner)).json()
    assert [(i["error_type"], i["task_id"]) for i in incidents] == [("KeyError", "load_orders")]

    [pipeline] = client.get(f"/v1/tenants/{tenant_id}/pipelines", headers=auth(owner)).json()
    assert (pipeline["orchestrator"], pipeline["autonomy_level"]) == ("airflow", 1)


def test_webhook_requires_a_valid_api_key(client: TestClient, make_token: TokenFactory) -> None:
    user_token, _, _ = make_token()
    for headers in ({}, auth(user_token), auth("ark_000000000000_" + "x" * 43)):
        assert client.post("/v1/events/runs", json=FAILED_RUN, headers=headers).status_code == 401


def test_webhook_requires_ingest_permission(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    account = client.post(
        f"/v1/tenants/{tenant_id}/service-accounts",
        json={"name": "lecture", "permissions": ["incidents:read"]},
        headers=auth(owner),
    ).json()
    key = client.post(
        f"/v1/tenants/{tenant_id}/service-accounts/{account['id']}/keys",
        json={"expires_in_days": 1},
        headers=auth(owner),
    ).json()["key"]
    assert client.post("/v1/events/runs", json=FAILED_RUN, headers=auth(key)).status_code == 403


def test_api_key_cannot_use_user_endpoints(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    key = create_ingest_key(client, owner, tenant_id)
    assert client.get("/v1/me", headers=auth(key)).status_code == 401
    assert client.get(f"/v1/tenants/{tenant_id}/incidents", headers=auth(key)).status_code == 401


def test_revoked_key_stops_working(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    key = create_ingest_key(client, owner, tenant_id)
    [account] = client.get(f"/v1/tenants/{tenant_id}/service-accounts", headers=auth(owner)).json()

    disabled = client.delete(
        f"/v1/tenants/{tenant_id}/service-accounts/{account['id']}", headers=auth(owner)
    )
    assert disabled.status_code == 204
    assert client.post("/v1/events/runs", json=FAILED_RUN, headers=auth(key)).status_code == 401


def test_key_creation_requires_users_manage(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    reader, _, reader_email = make_token()
    invitation = client.post(
        f"/v1/tenants/{tenant_id}/invitations",
        json={"email": reader_email, "role": "reader"},
        headers=auth(owner),
    ).json()
    client.post("/v1/invitations/accept", json={"token": invitation["token"]}, headers=auth(reader))

    response = client.post(
        f"/v1/tenants/{tenant_id}/service-accounts",
        json={"name": "x", "permissions": ["events:ingest"]},
        headers=auth(reader),
    )
    assert response.status_code == 403


def test_incident_detail_shows_diagnosis(
    client: TestClient, make_token: TokenFactory, app_url: str
) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    key = create_ingest_key(client, owner, tenant_id)
    incident_id = client.post("/v1/events/runs", json=FAILED_RUN, headers=auth(key)).json()[
        "incident_id"
    ]

    path = f"/v1/tenants/{tenant_id}/incidents/{incident_id}"
    assert client.get(path, headers=auth(owner)).json()["diagnosis"] is None

    async def run_worker_step() -> None:
        db = Database(app_url, min_size=1, max_size=1)
        await db.open()
        try:
            await diagnosis.qualify_incident(db, tenant_id, UUID(incident_id))
        finally:
            await db.close()

    asyncio.run(run_worker_step())

    detail = client.get(path, headers=auth(owner)).json()
    assert detail["incident"]["status"] == "diagnosed"
    assert detail["diagnosis"]["category"] == "schema"
    assert detail["diagnosis"]["subcategory"] == "column_missing"
    assert "client_id" in detail["diagnosis"]["cause"]

    stranger, _, _ = make_token()
    assert client.get(path, headers=auth(stranger)).status_code == 404
