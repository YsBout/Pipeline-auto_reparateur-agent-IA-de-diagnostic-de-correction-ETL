from api_testing import TokenFactory, auth, create_tenant
from fastapi.testclient import TestClient

AIRFLOW = {
    "kind": "airflow",
    "name": "airflow-prod",
    "config": {"base_url": "https://airflow.test", "username": "airflow"},
    "secret": "mot-de-passe-airflow",
}


def test_connector_lifecycle(client: TestClient, make_token: TokenFactory) -> None:
    owner, owner_id, email = make_token()
    tenant_id = create_tenant(client, owner)
    base = f"/v1/tenants/{tenant_id}"

    stale, _, _ = make_token(owner_id, email, issued_ago=3600)
    assert client.post(f"{base}/connectors", json=AIRFLOW, headers=auth(stale)).status_code == 401

    created = client.post(f"{base}/connectors", json=AIRFLOW, headers=auth(owner))
    assert created.status_code == 201, created.text
    assert "mot-de-passe" not in created.text and created.json()["health"] == "unknown"
    assert "mot-de-passe" not in client.get(f"{base}/connectors", headers=auth(owner)).text

    invalid = client.post(
        f"{base}/connectors",
        json={**AIRFLOW, "name": "x", "config": {"base_url": "ftp://x"}},
        headers=auth(owner),
    )
    assert invalid.status_code == 422

    pipeline = client.post(
        f"{base}/pipelines",
        json={"name": "Commandes", "orchestrator": "airflow", "external_id": "orders_daily"},
        headers=auth(owner),
    ).json()
    attached = client.put(
        f"{base}/pipelines/{pipeline['id']}/connector",
        json={"connector_id": created.json()["id"]},
        headers=auth(owner),
    )
    assert attached.status_code == 204

    connector_url = f"{base}/connectors/{created.json()['id']}"
    edited = client.patch(
        connector_url,
        json={"name": "airflow-recette", "config": {"base_url": "https://airflow2.test"}},
        headers=auth(owner),
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["name"] == "airflow-recette" and edited.json()["has_secret"] is True
    assert edited.json()["config"]["base_url"] == "https://airflow2.test"
    bad = {"name": "x", "config": {"base_url": "ftp://x"}}
    assert client.patch(connector_url, json=bad, headers=auth(owner)).status_code == 422
    missing = f"{base}/connectors/00000000-0000-0000-0000-000000000000"
    assert client.patch(missing, json={"name": "x"}, headers=auth(owner)).status_code == 404

    assert (
        client.delete(f"{base}/connectors/{created.json()['id']}", headers=auth(owner)).status_code
        == 204
    )
    assert client.get(f"{base}/connectors", headers=auth(owner)).json() == []
