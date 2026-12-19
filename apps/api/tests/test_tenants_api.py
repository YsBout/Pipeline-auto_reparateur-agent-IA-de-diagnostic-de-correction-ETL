import secrets
from uuid import UUID

from api_testing import TokenFactory
from fastapi.testclient import TestClient


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _slug(prefix: str) -> str:
    return f"{prefix}-{secrets.token_hex(4)}"


def _create_tenant(client: TestClient, token: str, slug: str) -> UUID:
    response = client.post("/v1/tenants", json={"name": slug, "slug": slug}, headers=_auth(token))
    assert response.status_code == 201, response.text
    return UUID(response.json()["tenant"]["id"])


def test_me_creates_profile_on_first_visit(client: TestClient, make_token: TokenFactory) -> None:
    token, user_id, email = make_token()
    body = client.get("/v1/me", headers=_auth(token)).json()
    assert body == {
        "user": {"id": str(user_id), "email": email, "display_name": None},
        "tenants": [],
        "assurance": {"aal": "aal1", "sso": False},
    }


def test_tenant_lifecycle(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = _create_tenant(client, owner, _slug("acme"))

    me = client.get("/v1/me", headers=_auth(owner)).json()
    assert [t["role_key"] for t in me["tenants"]] == ["owner"]

    roles = client.get(f"/v1/tenants/{tenant_id}/roles", headers=_auth(owner)).json()
    assert {r["key"] for r in roles} == {"owner", "admin", "validator", "reader", "auditor"}

    # Invitation d'un validateur, acceptée par l'invité.
    invitee, invitee_id, invitee_email = make_token()
    created = client.post(
        f"/v1/tenants/{tenant_id}/invitations",
        json={"email": invitee_email, "role": "validator"},
        headers=_auth(owner),
    )
    assert created.status_code == 201
    accepted = client.post(
        "/v1/invitations/accept", json={"token": created.json()["token"]}, headers=_auth(invitee)
    )
    assert accepted.json() == {"tenant_id": str(tenant_id)}

    members = client.get(f"/v1/tenants/{tenant_id}/members", headers=_auth(invitee)).json()
    assert {m["role_key"] for m in members} == {"owner", "validator"}

    # Un validateur ne gère ni les utilisateurs ni l'audit.
    forbidden = client.post(
        f"/v1/tenants/{tenant_id}/invitations",
        json={"email": "x@example.com", "role": "reader"},
        headers=_auth(invitee),
    )
    assert forbidden.status_code == 403
    assert (
        client.get(f"/v1/tenants/{tenant_id}/audit-events", headers=_auth(invitee)).status_code
        == 403
    )

    # Le propriétaire promeut puis retire le membre.
    update = client.patch(
        f"/v1/tenants/{tenant_id}/members/{invitee_id}",
        json={"role": "reader"},
        headers=_auth(owner),
    )
    assert update.status_code == 204
    removed = client.delete(f"/v1/tenants/{tenant_id}/members/{invitee_id}", headers=_auth(owner))
    assert removed.status_code == 204
    assert client.get(f"/v1/tenants/{tenant_id}", headers=_auth(invitee)).status_code == 404

    events = client.get(f"/v1/tenants/{tenant_id}/audit-events", headers=_auth(owner)).json()
    assert [e["action"] for e in events] == [
        "tenant.created",
        "invitation.created",
        "membership.created",
        "membership.role_changed",
        "membership.removed",
    ]
    verify = client.get(f"/v1/tenants/{tenant_id}/audit-events/verify", headers=_auth(owner))
    assert verify.json() == {"intact": True, "first_broken_seq": None}


def test_non_member_gets_404(client: TestClient, make_token: TokenFactory) -> None:
    owner, _, _ = make_token()
    tenant_id = _create_tenant(client, owner, _slug("secret"))
    stranger, _, _ = make_token()
    for path in ("", "/roles", "/members", "/audit-events"):
        response = client.get(f"/v1/tenants/{tenant_id}{path}", headers=_auth(stranger))
        assert response.status_code == 404, path


def test_business_errors_are_translated(client: TestClient, make_token: TokenFactory) -> None:
    owner, owner_id, _ = make_token()
    slug = _slug("dup")
    tenant_id = _create_tenant(client, owner, slug)

    duplicate = client.post("/v1/tenants", json={"name": "x", "slug": slug}, headers=_auth(owner))
    assert duplicate.status_code == 409

    last_owner = client.delete(f"/v1/tenants/{tenant_id}/members/{owner_id}", headers=_auth(owner))
    assert last_owner.status_code == 409

    bad_token = client.post(
        "/v1/invitations/accept", json={"token": "x" * 40}, headers=_auth(owner)
    )
    assert bad_token.status_code == 400

    invalid_slug = client.post(
        "/v1/tenants", json={"name": "x", "slug": "Pas Valide"}, headers=_auth(owner)
    )
    assert invalid_slug.status_code == 422


def test_custom_roles_api(client: TestClient, make_token: TokenFactory) -> None:
    from api_testing import auth, create_tenant

    owner, _, _ = make_token()
    tenant_id = create_tenant(client, owner)
    base = f"/v1/tenants/{tenant_id}"

    permissions = client.get(f"{base}/permissions", headers=auth(owner)).json()
    assert {"key": "tenant:delete", "owner_only": True} in permissions
    created = client.post(
        f"{base}/roles",
        json={"key": "astreinte", "name": "Astreinte", "permissions": ["incidents:read"]},
        headers=auth(owner),
    )
    assert created.status_code == 201, created.text
    refused = client.post(
        f"{base}/roles",
        json={"key": "proprio", "name": "Proprio", "permissions": ["data:export"]},
        headers=auth(owner),
    )
    assert refused.status_code == 403
    renamed = client.patch(
        f"{base}/roles/astreinte", json={"name": "Astreinte nuit"}, headers=auth(owner)
    )
    assert renamed.json()["name"] == "Astreinte nuit"
    assert (
        client.patch(f"{base}/roles/reader", json={"name": "x"}, headers=auth(owner)).status_code
        == 409
    )
    assert client.delete(f"{base}/roles/astreinte", headers=auth(owner)).status_code == 204


def test_member_suspension_and_account_deletion(
    client: TestClient, make_token: TokenFactory
) -> None:
    owner, _, _ = make_token()
    tenant_id = _create_tenant(client, owner, _slug("suspend"))
    member, member_id, member_email = make_token()
    invitation = client.post(
        f"/v1/tenants/{tenant_id}/invitations",
        json={"email": member_email, "role": "reader"},
        headers=_auth(owner),
    ).json()
    client.post(
        "/v1/invitations/accept", json={"token": invitation["token"]}, headers=_auth(member)
    )

    status_url = f"/v1/tenants/{tenant_id}/members/{member_id}/status"
    assert client.put(status_url, json={"disabled": True}, headers=_auth(owner)).status_code == 204
    assert client.get(f"/v1/tenants/{tenant_id}", headers=_auth(member)).status_code == 404
    me = client.get("/v1/me", headers=_auth(member)).json()
    assert [t["disabled"] for t in me["tenants"]] == [True]

    assert client.put(status_url, json={"disabled": False}, headers=_auth(owner)).status_code == 204
    assert client.get(f"/v1/tenants/{tenant_id}", headers=_auth(member)).status_code == 200

    # On ne se suspend pas soi-même depuis l'équipe.
    owner_id = client.get("/v1/me", headers=_auth(owner)).json()["user"]["id"]
    own_url = f"/v1/tenants/{tenant_id}/members/{owner_id}/status"
    assert client.put(own_url, json={"disabled": True}, headers=_auth(owner)).status_code == 422

    events = client.get(f"/v1/tenants/{tenant_id}/audit-events", headers=_auth(owner)).json()
    assert [e["action"] for e in events][-2:] == ["membership.disabled", "membership.enabled"]

    # Supprimer son compte demande une authentification récente.
    stale, _, _ = make_token(member_id, member_email, issued_ago=3600)
    assert client.post("/v1/me/delete", headers=_auth(stale)).status_code == 401
    done = client.post("/v1/me/delete", headers=_auth(member)).json()
    assert done == {"tenants_erased": 0, "memberships_removed": 1, "identity_deleted": False}
    members = client.get(f"/v1/tenants/{tenant_id}/members", headers=_auth(owner)).json()
    assert member_id not in [m["user"]["id"] for m in members]

    # Le seul propriétaire supprime son compte : le tenant est effacé.
    deleted = client.post("/v1/me/delete", headers=_auth(owner)).json()
    assert deleted["tenants_erased"] == 1
    assert client.get("/v1/me", headers=_auth(owner)).json()["tenants"] == []
