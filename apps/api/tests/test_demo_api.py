import base64
import os
from pathlib import Path

import pytest
from api_testing import JWT_SECRET, TokenFactory, auth, create_tenant
from fastapi.testclient import TestClient

from autorepair_api.main import create_app
from autorepair_core import Environment, Settings
from autorepair_core.events import INCIDENT_OPENED, RecordingPublisher


def demo_client(app_url: str, publisher: RecordingPublisher, **overrides: object) -> TestClient:
    settings = Settings(
        _env_file=None,
        database_url=app_url,
        supabase_jwt_secret=JWT_SECRET,
        secrets_master_key=base64.b64encode(os.urandom(32)).decode(),
        **overrides,  # type: ignore[arg-type]
    )
    return TestClient(create_app(settings, publisher))


def test_demo_opens_an_incident_on_the_local_database(
    app_url: str, admin_url: str, tmp_path: Path, make_token: TokenFactory
) -> None:
    publisher = RecordingPublisher()
    with demo_client(
        app_url, publisher, demo_admin_database_url=admin_url, dev_workspaces_dir=str(tmp_path)
    ) as client:
        token, _, _ = make_token()
        tenant_id = create_tenant(client, token)
        response = client.post(f"/v1/tenants/{tenant_id}/demo", headers=auth(token))
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["incident_created"] and body["incident_id"]
        assert publisher.events == [
            (INCIDENT_OPENED, {"tenant_id": str(tenant_id), "incident_id": body["incident_id"]})
        ]
        # Le pipeline et sa source apparaissent dans les intégrations.
        connectors = client.get(f"/v1/tenants/{tenant_id}/connectors", headers=auth(token)).json()
        assert [c["kind"] for c in connectors] == ["postgres"]

        again = client.post(f"/v1/tenants/{tenant_id}/demo", headers=auth(token)).json()
        assert again["incident_id"] == body["incident_id"] and not again["incident_created"]
        assert len(publisher.events) == 1


def test_demo_needs_its_settings(app_url: str, make_token: TokenFactory) -> None:
    with demo_client(app_url, RecordingPublisher()) as client:
        token, _, _ = make_token()
        tenant_id = create_tenant(client, token)
        response = client.post(f"/v1/tenants/{tenant_id}/demo", headers=auth(token))
        assert response.status_code == 409 and "DEV_WORKSPACES_DIR" in response.text


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
def test_demo_does_not_exist_outside_development(
    app_url: str, admin_url: str, tmp_path: Path, make_token: TokenFactory, environment: Environment
) -> None:
    with demo_client(
        app_url, RecordingPublisher(), app_env=environment, demo_admin_database_url=admin_url,
        dev_workspaces_dir=str(tmp_path),
    ) as client:  # fmt: skip
        token, _, _ = make_token()
        tenant_id = create_tenant(client, token)
        assert client.post(f"/v1/tenants/{tenant_id}/demo", headers=auth(token)).status_code == 404
