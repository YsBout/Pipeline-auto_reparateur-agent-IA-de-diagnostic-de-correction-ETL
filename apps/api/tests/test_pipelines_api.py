from api_testing import TokenFactory, auth, create_tenant
from fastapi.testclient import TestClient

from autorepair_core.events import RecordingPublisher


def test_pipeline_management_and_kill_switch(client: TestClient, make_token: TokenFactory) -> None:
    owner, owner_id, owner_email = make_token()
    tenant_id = create_tenant(client, owner)

    created = client.post(
        f"/v1/tenants/{tenant_id}/pipelines",
        json={"name": "Ventes", "orchestrator": "dbt", "external_id": "sales"},
        headers=auth(owner),
    )
    assert created.status_code == 201
    pipeline_id = created.json()["id"]

    duplicate = client.post(
        f"/v1/tenants/{tenant_id}/pipelines",
        json={"name": "Ventes", "orchestrator": "dbt", "external_id": "sales"},
        headers=auth(owner),
    )
    assert duplicate.status_code == 409

    observation = client.patch(
        f"/v1/tenants/{tenant_id}/pipelines/{pipeline_id}",
        json={"autonomy_level": 0},
        headers=auth(owner),
    )
    assert observation.json()["autonomy_level"] == 0
    # Changer le niveau d'autonomie demande une authentification récente ; le nom, non.
    stale, _, _ = make_token(owner_id, owner_email, issued_ago=3600)
    url = f"/v1/tenants/{tenant_id}/pipelines/{pipeline_id}"
    assert client.patch(url, json={"autonomy_level": 1}, headers=auth(stale)).status_code == 401
    assert client.patch(url, json={"name": "Ventes UE"}, headers=auth(stale)).status_code == 200

    not_yet = client.patch(
        f"/v1/tenants/{tenant_id}/pipelines/{pipeline_id}",
        json={"autonomy_level": 3},
        headers=auth(owner),
    )
    assert not_yet.status_code == 422

    paused = client.put(
        f"/v1/tenants/{tenant_id}/agent", json={"paused": True}, headers=auth(owner)
    )
    assert paused.status_code == 204
    me = client.get("/v1/me", headers=auth(owner)).json()
    assert me["tenants"][0]["tenant"]["agent_paused"] is True


def test_bench_is_queued_once_per_pipeline(
    client: TestClient, make_token: TokenFactory, publisher: RecordingPublisher
) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    pipeline = client.post(
        f"/v1/tenants/{tenant_id}/pipelines",
        json={"name": "Essai", "orchestrator": "dbt", "external_id": "essai"},
        headers=auth(owner),
    ).json()

    queued = client.post(
        f"/v1/tenants/{tenant_id}/pipelines/{pipeline['id']}/bench", headers=auth(owner)
    )
    assert queued.status_code == 202, queued.text
    run = queued.json()
    assert run["status"] == "queued"
    assert publisher.events[-1] == (
        "autorepair/bench.requested",
        {"tenant_id": str(tenant_id), "run_id": run["id"]},
    )
    again = client.post(
        f"/v1/tenants/{tenant_id}/pipelines/{pipeline['id']}/bench", headers=auth(owner)
    )
    assert again.status_code == 409
    listed = client.get(f"/v1/tenants/{tenant_id}/bench-runs", headers=auth(owner)).json()
    assert [r["id"] for r in listed] == [run["id"]]


def test_pipeline_deletion(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    base = f"/v1/tenants/{tenant_id}/pipelines"
    pipeline = client.post(
        base, json={"name": "Ventes", "orchestrator": "dbt", "external_id": "ventes"},
        headers=auth(owner),
    ).json()  # fmt: skip

    stranger, _, _ = make_token()
    assert client.delete(f"{base}/{pipeline['id']}", headers=auth(stranger)).status_code in (
        403,
        404,
    )

    deleted = client.delete(f"{base}/{pipeline['id']}", headers=auth(owner))
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"incidents": 0, "runs": 0, "channels_disabled": 0}
    assert client.get(base, headers=auth(owner)).json() == []
    assert client.delete(f"{base}/{pipeline['id']}", headers=auth(owner)).status_code == 404
