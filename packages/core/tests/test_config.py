import pytest

from autorepair_core import Environment, Settings


def test_defaults_target_local_services() -> None:
    settings = Settings(_env_file=None)

    assert settings.app_env is Environment.DEVELOPMENT
    assert settings.inngest_dev is True
    assert "127.0.0.1:54322" in settings.database_url
    assert not settings.is_production


def test_reads_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "valeur-confidentielle")

    settings = Settings(_env_file=None)

    assert settings.is_production
    assert settings.supabase_service_role_key is not None
    assert "valeur-confidentielle" not in repr(settings)
