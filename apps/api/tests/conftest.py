import base64
import os
import time
from collections.abc import Iterator
from uuid import UUID, uuid4

import jwt
import pytest
from api_testing import JWT_SECRET, TokenFactory
from fastapi.testclient import TestClient

from autorepair_api.main import create_app
from autorepair_core import Settings
from autorepair_core.events import RecordingPublisher


@pytest.fixture
def publisher() -> RecordingPublisher:
    return RecordingPublisher()


@pytest.fixture
def client(app_url: str, publisher: RecordingPublisher) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        database_url=app_url,
        supabase_jwt_secret=JWT_SECRET,
        secrets_master_key=base64.b64encode(os.urandom(32)).decode(),
    )
    with TestClient(create_app(settings, publisher)) as test_client:
        yield test_client


@pytest.fixture
def make_token() -> TokenFactory:
    """Jeton au format Supabase Auth ; renvoie (jeton, identifiant, e-mail)."""

    def factory(
        user_id: UUID | None = None,
        email: str | None = None,
        *,
        role: str = "authenticated",
        expires_in: int = 3600,
        secret: str = JWT_SECRET,
        issued_ago: int = 0,
        extra: dict[str, object] | None = None,
    ) -> tuple[str, UUID, str]:
        user_id = user_id or uuid4()
        email = email or f"user-{user_id.hex[:12]}@example.com"
        claims = {
            "sub": str(user_id),
            "email": email,
            "role": role,
            "aud": "authenticated",
            "exp": int(time.time()) + expires_in,
            "iat": int(time.time()) - issued_ago,
            **(extra or {}),
        }
        return jwt.encode(claims, secret, algorithm="HS256"), user_id, email

    return factory
