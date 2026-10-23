import pytest
from api_testing import TokenFactory
from fastapi.testclient import TestClient


def test_missing_token_is_rejected(client: TestClient) -> None:
    response = client.get("/v1/me")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"expires_in": -10},
        {"role": "anon"},
        {"secret": "un-autre-secret-de-trente-deux-caracteres-min"},
    ],
    ids=["expiré", "anonyme", "mauvaise-signature"],
)
def test_invalid_tokens_are_rejected(
    client: TestClient, make_token: TokenFactory, kwargs: dict[str, object]
) -> None:
    token, _, _ = make_token(**kwargs)
    response = client.get("/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401


def test_unsigned_token_is_rejected(client: TestClient) -> None:
    import jwt

    token = jwt.encode({"sub": "x", "role": "authenticated"}, key=None, algorithm="none")
    response = client.get("/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
