"""Effacement de l'identité de connexion dans Supabase Auth."""

from uuid import uuid4

import httpx

from autorepair_api.auth import delete_auth_identity
from autorepair_core import Settings


def _settings(key: str | None) -> Settings:
    return Settings(supabase_url="https://auth.exemple.test/", supabase_service_role_key=key)


async def test_deletes_identity_with_service_key() -> None:
    user_id = uuid4()
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(handler)
    assert await delete_auth_identity(_settings("cle-de-service"), user_id, transport)
    assert seen[0].method == "DELETE"
    assert str(seen[0].url) == f"https://auth.exemple.test/auth/v1/admin/users/{user_id}"
    assert seen[0].headers["authorization"] == "Bearer cle-de-service"


async def test_reports_failure_without_key_or_on_error() -> None:
    user_id = uuid4()
    assert not await delete_auth_identity(_settings(None), user_id)
    refused = httpx.MockTransport(lambda _: httpx.Response(403))
    assert not await delete_auth_identity(_settings("cle"), user_id, refused)
    already_gone = httpx.MockTransport(lambda _: httpx.Response(404))
    assert await delete_auth_identity(_settings("cle"), user_id, already_gone)
