import pytest
from pydantic import SecretStr

from autorepair_core.config import Environment, Settings
from autorepair_core.events import make_inngest_client


def hosted(**values: object) -> Settings:
    return Settings(_env_file=None, app_env=Environment.PRODUCTION, **values)  # type: ignore[arg-type]


def test_dev_mode_is_refused_outside_development() -> None:
    """Le mode dev désactive la vérification de signature des appels reçus par le worker."""
    with pytest.raises(RuntimeError, match="INNGEST_DEV"):
        make_inngest_client(hosted(inngest_dev=True), "autorepair-worker", serves_functions=True)


def test_hosted_worker_requires_its_signing_key() -> None:
    with pytest.raises(RuntimeError, match="INNGEST_SIGNING_KEY"):
        make_inngest_client(hosted(inngest_dev=False), "autorepair-worker", serves_functions=True)
    make_inngest_client(
        hosted(inngest_dev=False, inngest_signing_key=SecretStr("signkey-prod-0123456789abcdef")),
        "autorepair-worker",
        serves_functions=True,
    )


def test_hosted_api_requires_its_event_key() -> None:
    with pytest.raises(RuntimeError, match="INNGEST_EVENT_KEY"):
        make_inngest_client(hosted(inngest_dev=False), "autorepair-api")
    make_inngest_client(hosted(inngest_dev=False, inngest_event_key=SecretStr("cle")), "api")


def test_development_keeps_the_local_dev_server() -> None:
    make_inngest_client(Settings(_env_file=None), "autorepair-worker", serves_functions=True)
