import base64
import os
from collections.abc import Iterator

import pytest
from api_testing import JWT_SECRET, TokenFactory, auth, create_tenant
from fastapi.testclient import TestClient

from autorepair_api.main import create_app
from autorepair_core import Settings
from autorepair_core.events import RecordingPublisher
from autorepair_core.notifications.senders import DeliveryError, Message


class Outbox:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[tuple[list[str], Message]] = []
        self.fail = fail

    async def email(self, recipients: list[str], message: Message) -> None:
        if self.fail:
            raise DeliveryError("serveur indisponible")
        self.sent.append((recipients, message))

    async def slack(self, webhook_url: str, message: Message) -> None:
        raise AssertionError("pas de Slack ici")


def _client(app_url: str, outbox: Outbox) -> TestClient:
    settings = Settings(
        _env_file=None,
        database_url=app_url,
        supabase_jwt_secret=JWT_SECRET,
        secrets_master_key=base64.b64encode(os.urandom(32)).decode(),
        app_url="https://app.exemple.fr",
    )
    return TestClient(create_app(settings, RecordingPublisher(), sender=outbox))


@pytest.fixture
def outbox() -> Outbox:
    return Outbox()


@pytest.fixture
def mail_client(app_url: str, outbox: Outbox) -> Iterator[TestClient]:
    with _client(app_url, outbox) as client:
        yield client


def test_invitation_is_emailed_with_its_link(
    mail_client: TestClient, outbox: Outbox, make_token: TokenFactory
) -> None:
    owner, _, _ = make_token()
    tenant_id = create_tenant(mail_client, owner)

    response = mail_client.post(
        f"/v1/tenants/{tenant_id}/invitations",
        json={"email": "ada@exemple.fr", "role": "validator"},
        headers=auth(owner),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["emailed"] is True
    [(recipients, message)] = outbox.sent
    assert recipients == ["ada@exemple.fr"]
    assert message.link is not None and message.link.startswith(
        "https://app.exemple.fr/invitations/accept#token="
    )
    assert "Validateur" in message.lines[0]


def test_failed_email_keeps_the_link(app_url: str, make_token: TokenFactory) -> None:
    with _client(app_url, Outbox(fail=True)) as client:
        owner, _, _ = make_token()
        tenant_id = create_tenant(client, owner)
        response = client.post(
            f"/v1/tenants/{tenant_id}/invitations",
            json={"email": "bob@exemple.fr", "role": "reader"},
            headers=auth(owner),
        )
    assert response.status_code == 201
    assert response.json()["emailed"] is False and response.json()["token"]
