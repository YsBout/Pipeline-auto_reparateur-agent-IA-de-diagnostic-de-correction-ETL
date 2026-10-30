"""Création de l'App GitHub par manifeste : réglages, échange du code, écriture de .env."""

import json
from pathlib import Path

import httpx
import pytest

from autorepair_core.config import Settings
from autorepair_core.git import manifest

PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\nAbCd==\n-----END RSA PRIVATE KEY-----\n"


def test_manifest_asks_only_what_the_agent_needs() -> None:
    built = manifest.build_manifest(
        name="autorepair-test",
        app_url="http://localhost:3000/",
        redirect_url="http://127.0.0.1:8765/callback",
    )
    assert built["default_permissions"] == {
        "contents": "write",
        "pull_requests": "write",
        "metadata": "read",
    }
    assert built["callback_urls"] == ["http://localhost:3000/git/github/callback"]
    assert built["request_oauth_on_install"] is True and built["public"] is False
    # Sans adresse publique, aucun webhook : GitHub refuse localhost, même inactif.
    assert "hook_attributes" not in built and "default_events" not in built
    assert "localhost" not in str(
        {k: v for k, v in built.items() if k not in {"url", "callback_urls"}}
    )
    with_hook = manifest.build_manifest(
        name="x",
        app_url="http://localhost:3000",
        redirect_url="r",
        webhook_url="https://api.test/v1/webhooks/github",
    )
    assert with_hook["hook_attributes"] == {
        "url": "https://api.test/v1/webhooks/github",
        "active": True,
    }
    assert with_hook["default_events"] == ["pull_request"]
    assert (
        manifest.creation_url("s", "acme")
        == "https://github.com/organizations/acme/settings/apps/new?state=s"
    )
    # La page locale échappe le manifeste.
    page = manifest.form_page(
        "https://github.com/settings/apps/new?state=s", {"name": '"><script>'}
    )
    assert '"><script>' not in page and "&gt;&lt;script&gt;" in page


def test_code_is_exchanged_and_env_written(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/app-manifests/abc123/conversions"
        return httpx.Response(
            201,
            json={
                "id": 4242, "slug": "autorepair-test", "pem": PEM, "client_id": "Iv23li",
                "client_secret": "cs-1", "webhook_secret": "wh-1", "owner": {"login": "ada"},
            },
        )  # fmt: skip

    values = manifest.convert("abc123", httpx.MockTransport(handler))
    with pytest.raises(manifest.ManifestError):
        manifest.convert("../../evil", httpx.MockTransport(handler))

    env = tmp_path / ".env"
    old_key = '"-----BEGIN OLD-----\nvieux\n-----END OLD-----"'
    env.write_text(
        f"APP_ENV=development\nGITHUB_APP_ID=\nGITHUB_APP_PRIVATE_KEY={old_key}\nOTHER=1\n"
    )
    manifest.write_env(env, values)
    text = env.read_text()
    assert "vieux" not in text and "OTHER=1" in text and text.count("GITHUB_APP_ID=") == 1
    settings = Settings(_env_file=env)
    assert settings.github_app_id == "4242" and settings.github_app_slug == "autorepair-test"
    assert settings.github_app_private_key is not None
    assert settings.github_app_private_key.get_secret_value() == PEM.strip()
    assert settings.github_webhook_secret is not None
    assert json.dumps(values)  # sérialisable, rien d'exotique
