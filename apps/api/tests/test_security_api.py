"""Sécurité des comptes (F-02) : double authentification et SSO exigés par le tenant."""

from api_testing import TokenFactory, auth, create_tenant
from fastapi.testclient import TestClient

MFA = {"aal": "aal2", "amr": [{"method": "totp", "timestamp": 1}, {"method": "password"}]}
SSO = {"aal": "aal1", "amr": [{"method": "sso/saml", "timestamp": 1}]}


def policy(client: TestClient, tenant_id: object, token: str, **changes: object) -> int:
    current = client.get(f"/v1/tenants/{tenant_id}/policy", headers=auth(token)).json()
    return client.put(
        f"/v1/tenants/{tenant_id}/policy", json={**current, **changes}, headers=auth(token)
    ).status_code


def test_mfa_requirement_needs_an_aal2_token(client: TestClient, make_token: TokenFactory) -> None:
    owner, owner_id, email = make_token()
    tenant_id = create_tenant(client, owner)
    me = client.get("/v1/me", headers=auth(owner)).json()
    assert me["assurance"] == {"aal": "aal1", "sso": False}

    # On ne s'enferme pas dehors : il faut être connecté avec la double authentification.
    assert policy(client, tenant_id, owner, require_mfa=True) == 409
    strong, _, _ = make_token(owner_id, email, extra=MFA)
    assert policy(client, tenant_id, strong, require_mfa=True) == 200

    refused = client.get(f"/v1/tenants/{tenant_id}/incidents", headers=auth(owner))
    assert refused.status_code == 403
    assert refused.json()["detail"] == "double authentification requise par ce tenant"
    assert client.get(f"/v1/tenants/{tenant_id}/incidents", headers=auth(strong)).status_code == 200
    [membership] = client.get("/v1/me", headers=auth(owner)).json()["tenants"]
    assert membership["require_mfa"] is True and membership["require_sso"] is False


def test_sso_requirement_needs_an_sso_login(client: TestClient, make_token: TokenFactory) -> None:
    owner, owner_id, email = make_token()
    tenant_id = create_tenant(client, owner)

    assert policy(client, tenant_id, owner, require_sso=True) == 409
    via_sso, _, _ = make_token(owner_id, email, extra=SSO)
    assert client.get("/v1/me", headers=auth(via_sso)).json()["assurance"]["sso"] is True
    assert policy(client, tenant_id, via_sso, require_sso=True) == 200

    refused = client.get(f"/v1/tenants/{tenant_id}/incidents", headers=auth(owner))
    assert refused.status_code == 403
    assert refused.json()["detail"] == "connexion SSO requise par ce tenant"
    assert (
        client.get(f"/v1/tenants/{tenant_id}/incidents", headers=auth(via_sso)).status_code == 200
    )
