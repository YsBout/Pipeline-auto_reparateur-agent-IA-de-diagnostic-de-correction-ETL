"""Profils d'agent par pipeline : API (docs/SYSTEME_MULTI_AGENT.md, étape 5)."""

from api_testing import TokenFactory, auth, create_tenant
from fastapi.testclient import TestClient


def test_agent_profiles_flow_and_permissions(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    base = f"/v1/tenants/{tenant_id}"
    pipeline = client.post(
        f"{base}/pipelines",
        json={"name": "Ventes", "orchestrator": "dbt", "external_id": "ventes"},
        headers=auth(owner),
    ).json()

    body = {"name": "Critique", "agent_engine": "llm", "specialist_agents": ["reviewer"]}
    created = client.post(f"{base}/agent-profiles", json=body, headers=auth(owner))
    assert created.status_code == 201, created.text
    profile_id = created.json()["id"]
    assert client.post(f"{base}/agent-profiles", json=body, headers=auth(owner)).status_code == 409
    bad = {**body, "name": "Autre", "specialist_agents": ["inconnu"]}
    assert client.post(f"{base}/agent-profiles", json=bad, headers=auth(owner)).status_code == 422

    assigned = client.put(
        f"{base}/pipelines/{pipeline['id']}/agent-profile",
        json={"agent_profile_id": profile_id},
        headers=auth(owner),
    )
    assert assigned.status_code == 204
    [listed] = client.get(f"{base}/agent-profiles", headers=auth(owner)).json()
    assert listed["pipeline_ids"] == [pipeline["id"]]
    [reloaded] = client.get(f"{base}/pipelines", headers=auth(owner)).json()
    assert reloaded["agent_profile_id"] == profile_id

    # Un inconnu du tenant ne voit ni ne modifie rien.
    stranger, _, _ = make_token()
    assert client.get(f"{base}/agent-profiles", headers=auth(stranger)).status_code in (403, 404)
    assert client.delete(
        f"{base}/agent-profiles/{profile_id}", headers=auth(stranger)
    ).status_code in (403, 404)

    assert (
        client.delete(f"{base}/agent-profiles/{profile_id}", headers=auth(owner)).status_code == 204
    )
    [reloaded] = client.get(f"{base}/pipelines", headers=auth(owner)).json()
    assert reloaded["agent_profile_id"] is None


def test_unknown_model_is_refused_clearly(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    body = {
        "name": "Fort",
        "models": {"fix_generation": ["00000000-0000-0000-0000-000000000001"]},
    }
    refused = client.post(f"/v1/tenants/{tenant_id}/agent-profiles", json=body, headers=auth(owner))
    assert refused.status_code == 422
    assert "modèle inconnu" in refused.json()["detail"]
    embeddings = {"name": "Mémoire", "models": {"embeddings": []}}
    assert (
        client.post(
            f"/v1/tenants/{tenant_id}/agent-profiles", json=embeddings, headers=auth(owner)
        ).status_code
        == 422
    )
