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


def lineage(job: str, inputs: list[str], outputs: list[str]) -> dict[str, object]:
    return {
        "eventType": "COMPLETE",
        "eventTime": "2026-10-25T06:00:00Z",
        "producer": "https://github.com/OpenLineage/OpenLineage/tree/1.0.0/integration/airflow",
        "run": {"runId": "0192d1f0-0000-7000-8000-000000000000", "facets": {}},
        "job": {"namespace": "airflow-prod", "name": job, "facets": {}},
        "inputs": [
            {"namespace": "postgres://db", "name": n, "facets": {"schema": {}}} for n in inputs
        ],
        "outputs": [{"namespace": "postgres://db", "name": n} for n in outputs],
    }


def test_openlineage_events_feed_the_downstream_impact(
    client: TestClient, make_token: TokenFactory
) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    key = create_ingest_key(client, owner, tenant_id)

    for event in (
        lineage("orders_daily", ["raw.orders"], ["analytics.fct_orders"]),
        lineage("revenue", ["analytics.fct_orders"], ["analytics.fct_revenue"]),
        lineage("finance_export", ["analytics.fct_revenue"], []),
        lineage("autre", ["raw.customers"], ["analytics.dim_customers"]),
    ):
        response = client.post("/v1/events/lineage", json=event, headers=auth(key))
        assert response.status_code == 202, response.text
    assert (
        client.post(
            "/v1/events/lineage", json=lineage("x", [], []), headers=auth(owner)
        ).status_code
        == 401
    )

    incident = client.post("/v1/events/runs", json=FAILED_RUN, headers=auth(key)).json()[
        "incident_id"
    ]
    impact = client.get(
        f"/v1/tenants/{tenant_id}/incidents/{incident}/lineage", headers=auth(owner)
    ).json()

    assert impact["job"] == {"namespace": "airflow-prod", "name": "orders_daily"}
    assert [(d["name"], d["depth"]) for d in impact["datasets"]] == [
        ("analytics.fct_orders", 1),
        ("analytics.fct_revenue", 2),
    ]
    assert [(j["name"], j["depth"]) for j in impact["jobs"]] == [
        ("revenue", 1),
        ("finance_export", 2),
    ]
    assert impact["truncated"] is False


def test_an_incident_is_paused_then_relaunched(
    client: TestClient, make_token: TokenFactory, publisher: RecordingPublisher
) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    key = create_ingest_key(client, owner, tenant_id)
    incident_id = client.post("/v1/events/runs", json=FAILED_RUN, headers=auth(key)).json()[
        "incident_id"
    ]
    base = f"/v1/tenants/{tenant_id}/incidents/{incident_id}"

    paused = client.post(f"{base}/pause", headers=auth(owner))
    assert paused.status_code == 200, paused.text
    assert paused.json()["agent_paused_at"] is not None

    relaunched = client.post(f"{base}/relaunch", headers=auth(owner))
    assert relaunched.status_code == 200 and relaunched.json()["agent_paused_at"] is None
    assert publisher.events[-1] == (
        INCIDENT_OPENED,
        {"tenant_id": str(tenant_id), "incident_id": incident_id},
    )
    missing = f"/v1/tenants/{tenant_id}/incidents/00000000-0000-0000-0000-000000000000/pause"
    assert client.post(missing, headers=auth(owner)).status_code == 409


def test_an_incident_is_deleted_by_an_administrator(
    client: TestClient, make_token: TokenFactory
) -> None:
    owner, owner_id, email = make_token()
    tenant_id = create_tenant(client, owner)
    key = create_ingest_key(client, owner, tenant_id)
    incident_id = client.post("/v1/events/runs", json=FAILED_RUN, headers=auth(key)).json()[
        "incident_id"
    ]
    url = f"/v1/tenants/{tenant_id}/incidents/{incident_id}"

    stale, _, _ = make_token(owner_id, email, issued_ago=3600)
    assert client.delete(url, headers=auth(stale)).status_code == 401
    assert client.delete(url, headers=auth(owner)).status_code == 204
    assert client.get(url, headers=auth(owner)).status_code == 404
    assert client.delete(url, headers=auth(owner)).status_code == 404


def test_a_selection_of_incidents_is_deleted(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    key = create_ingest_key(client, owner, tenant_id)
    ids = [
        client.post(
            "/v1/events/runs",
            json={**FAILED_RUN, "pipeline": {"external_id": name, "orchestrator": "airflow"}},
            headers=auth(key),
        ).json()["incident_id"]
        for name in ("commandes", "clients")
    ]
    missing = "00000000-0000-0000-0000-000000000000"

    response = client.post(
        f"/v1/tenants/{tenant_id}/incidents/delete",
        json={"incident_ids": [*ids, missing]},
        headers=auth(owner),
    )

    assert response.status_code == 200, response.text
    assert sorted(response.json()["deleted"]) == sorted(ids)
    assert response.json()["refused"] == {missing: "incident introuvable"}
    assert client.get(f"/v1/tenants/{tenant_id}/incidents", headers=auth(owner)).json() == []
