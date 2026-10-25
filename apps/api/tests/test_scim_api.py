"""Provisionnement SCIM 2.0 (F-02) : l'annuaire crée, désactive et supprime les membres."""

from api_testing import TokenFactory, auth, create_tenant
from fastapi.testclient import TestClient

SCIM = "application/scim+json"


def scim_user(email: str, **extra: object) -> dict[str, object]:
    return {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
        "userName": email,
        "name": {"givenName": "Ada", "familyName": "Lovelace"},
        "externalId": "entra-42",
        "active": True,
        **extra,
    }


def tenants_of(client: TestClient, token: str) -> list[dict[str, object]]:
    return client.get("/v1/me", headers=auth(token)).json()["tenants"]


def test_directory_provisions_and_deprovisions_members(
    client: TestClient, make_token: TokenFactory
) -> None:
    owner, _, owner_email = make_token()
    tenant_id = create_tenant(client, owner)
    assert client.get(f"/v1/tenants/{tenant_id}/scim", headers=auth(owner)).json() is None
    assert (
        client.put(
            f"/v1/tenants/{tenant_id}/scim", json={"role_key": "owner"}, headers=auth(owner)
        ).status_code
        == 422
    )
    enabled = client.put(
        f"/v1/tenants/{tenant_id}/scim", json={"role_key": "validator"}, headers=auth(owner)
    )
    assert enabled.status_code == 200, enabled.text
    directory = {"Authorization": f"Bearer {enabled.json()['token']}"}

    unauthorized = client.get("/scim/v2/Users", headers={"Authorization": "Bearer scim_faux"})
    assert unauthorized.status_code == 401
    assert unauthorized.headers["content-type"].startswith(SCIM)
    assert unauthorized.json()["schemas"] == ["urn:ietf:params:scim:api:messages:2.0:Error"]
    assert client.get("/scim/v2/ServiceProviderConfig", headers=directory).json()["patch"][
        "supported"
    ]

    # Provisionnée avant sa première connexion : membre dès qu'elle se connecte.
    ada, _, ada_email = make_token(email="ada.lovelace@exemple.fr")
    created = client.post(
        "/scim/v2/Users", json=scim_user("Ada.Lovelace@exemple.fr"), headers=directory
    )
    assert created.status_code == 201, created.text
    resource = created.json()
    assert (resource["userName"], resource["displayName"], resource["externalId"]) == (
        ada_email, "Ada Lovelace", "entra-42",
    )  # fmt: skip
    assert (
        client.post("/scim/v2/Users", json=scim_user(ada_email), headers=directory).status_code
        == 409
    )
    [membership] = tenants_of(client, ada)
    assert (membership["tenant"]["id"], membership["role_key"]) == (str(tenant_id), "validator")

    listed = client.get(
        "/scim/v2/Users", params={"filter": f'userName eq "{ada_email}"'}, headers=directory
    )
    assert (
        listed.json()["totalResults"] == 1 and listed.json()["Resources"][0]["id"] == resource["id"]
    )
    assert (
        client.get("/scim/v2/Users", params={"filter": "title pr"}, headers=directory).status_code
        == 400
    )

    # Désactivée (PATCH à la façon d'Entra ID) : plus membre ; réactivée : membre à nouveau.
    patch = {
        "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
        "Operations": [{"op": "Replace", "path": "active", "value": "False"}],
    }
    patched = client.patch(f"/scim/v2/Users/{resource['id']}", json=patch, headers=directory)
    assert patched.status_code == 200 and patched.json()["active"] is False
    assert tenants_of(client, ada) == []
    reactivate = {"Operations": [{"op": "replace", "value": {"active": True}}]}
    client.patch(f"/scim/v2/Users/{resource['id']}", json=reactivate, headers=directory)
    assert len(tenants_of(client, ada)) == 1

    # Suppression : plus d'adhésion, ressource introuvable.
    assert client.delete(f"/scim/v2/Users/{resource['id']}", headers=directory).status_code == 204
    assert tenants_of(client, ada) == []
    assert client.get(f"/scim/v2/Users/{resource['id']}", headers=directory).status_code == 404

    # Un propriétaire n'est jamais retiré par l'annuaire.
    mine = client.post("/scim/v2/Users", json=scim_user(owner_email), headers=directory).json()
    client.patch(f"/scim/v2/Users/{mine['id']}", json=patch, headers=directory)
    assert len(tenants_of(client, owner)) == 1

    # Désactivé, le jeton ne vaut plus rien.
    assert client.delete(f"/v1/tenants/{tenant_id}/scim", headers=auth(owner)).status_code == 204
    assert client.get("/scim/v2/Users", headers=directory).status_code == 401
