import pytest

from autorepair_core import network
from autorepair_core.config import Environment, Settings

DNS = {
    "airflow.acme.com": ["93.184.215.10"],
    "metadata.acme.com": ["169.254.169.254"],
    "mixte.acme.com": ["93.184.215.11", "10.0.0.3"],
    "v6.acme.com": ["2001:db8::1"],
    "public6.acme.com": ["2606:4700::1111"],
}


async def resolver(host: str, port: int) -> list[str]:
    if host not in DNS:
        raise OSError("nom inconnu")
    return DNS[host]


@pytest.mark.parametrize(
    "url",
    [
        "http://airflow.acme.com",  # pas HTTPS
        "https://user:pass@airflow.acme.com",  # identifiants dans l'URL
        "https://localhost:8080",
        "https://airflow.localhost",
        "https://airflow.internal",
        "https://airflow.local",
        "https://127.0.0.1",
        "https://10.1.2.3",
        "https://192.168.1.10",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]:8443",
        "https://[fd00::1]",
        "https://metadata.acme.com",  # nom public résolu vers une adresse interne
        "https://mixte.acme.com",  # une seule adresse interne suffit à refuser
        "https://v6.acme.com",  # plage de documentation : non publique
        "https://inconnu.acme.com",
        "https://airflow.acme.com:99999",
    ],
)
async def test_internal_targets_are_refused(url: str) -> None:
    with pytest.raises(network.InternalAddressError):
        await network.ensure_public_url(url, resolver)


async def test_public_targets_are_accepted() -> None:
    await network.ensure_public_url("https://airflow.acme.com/api/v1", resolver)
    await network.ensure_public_url("https://public6.acme.com", resolver)
    await network.ensure_public_url("https://93.184.215.10:8443", resolver)


async def test_connector_targets_by_kind() -> None:
    await network.ensure_public_connector(
        "postgres", {"host": "airflow.acme.com", "port": 5432}, resolver
    )
    with pytest.raises(network.InternalAddressError):
        await network.ensure_public_connector("postgres", {"host": "10.0.0.8"}, resolver)
    with pytest.raises(network.InternalAddressError):
        await network.ensure_public_connector(
            "dagster", {"graphql_url": "https://metadata.acme.com/graphql"}, resolver
        )
    await network.ensure_public_connector("s3", {"endpoint": "https://airflow.acme.com"}, resolver)


def test_only_development_is_not_hosted() -> None:
    assert not network.is_hosted(Settings(app_env=Environment.DEVELOPMENT))
    assert network.is_hosted(Settings(app_env=Environment.STAGING))
    assert network.is_hosted(Settings(app_env=Environment.PRODUCTION))
