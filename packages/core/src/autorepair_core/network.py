"""Cibles réseau fournies par un tenant : connecteurs (orchestrateurs, entrepôt, stockage S3)
et serveurs de modèles. Protection contre les requêtes vers le réseau interne (SSRF).

Sur la plateforme hébergée (préproduction, production), une adresse interne (boucle locale,
réseau privé, lien local comme le service de métadonnées du cloud) désignerait les serveurs
de la plateforme elle-même, pas ceux du client : elle est refusée, à l'enregistrement comme à
chaque connexion, après résolution DNS (un nom public peut pointer vers une adresse interne).
En développement, Airflow, l'entrepôt ou Ollama tournent sur le poste : rien n'est refusé.
"""

import asyncio
import ipaddress
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

from autorepair_core.config import Environment, Settings

Resolver = Callable[[str, int], Awaitable[list[str]]]

_INTERNAL_SUFFIXES = (".localhost", ".local", ".internal")
INTERNAL_ADDRESS = "adresse interne refusée : exposez le service par une adresse publique"


class InternalAddressError(ValueError):
    pass


def is_hosted(settings: Settings) -> bool:
    return settings.app_env is not Environment.DEVELOPMENT


async def system_resolver(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port)
    return [str(info[4][0]) for info in infos]


def _is_global(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])  # sans l'identifiant de zone IPv6
    # `is_global` est une propriété d'ipaddress, pas une méthode.
    return ip.is_global  # nosemgrep: is-function-without-parentheses


async def ensure_public_host(host: str, port: int, resolver: Resolver | None = None) -> None:
    """Toutes les adresses du nom doivent être publiques."""
    name = host.strip().rstrip(".").lower()
    if not name or name == "localhost" or name.endswith(_INTERNAL_SUFFIXES):
        raise InternalAddressError(INTERNAL_ADDRESS)
    literal = name.strip("[]")
    try:
        ipaddress.ip_address(literal)
    except ValueError:
        try:
            addresses = await (resolver or system_resolver)(name, port)
        except OSError as exc:
            raise InternalAddressError(f"nom introuvable : {host}") from exc
    else:
        addresses = [literal]
    try:
        public = bool(addresses) and all(_is_global(a) for a in addresses)
    except ValueError:
        public = False
    if not public:
        raise InternalAddressError(INTERNAL_ADDRESS)


async def ensure_public_url(url: str, resolver: Resolver | None = None) -> None:
    """URL d'un service joignable par Internet, en HTTPS, sans identifiants."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise InternalAddressError("plateforme hébergée : l'URL doit être en HTTPS")
    if parts.username or parts.password:
        raise InternalAddressError("pas d'identifiants dans l'URL")
    try:
        port = parts.port or 443
    except ValueError as exc:
        raise InternalAddressError("port invalide dans l'URL") from exc
    await ensure_public_host(parts.hostname, port, resolver)


async def ensure_public_connector(
    kind: str, config: dict[str, Any], resolver: Resolver | None = None
) -> None:
    """Cible d'un connecteur, selon son type."""
    if kind == "postgres":
        await ensure_public_host(str(config["host"]), int(config.get("port") or 5432), resolver)
        return
    field = {
        "airflow": "base_url",
        "prefect": "api_url",
        "dagster": "graphql_url",
        "dbt_cloud": "base_url",
        "s3": "endpoint",
    }.get(kind)
    if field is None:
        raise InternalAddressError(f"type de connecteur inconnu : {kind}")
    await ensure_public_url(str(config[field]), resolver)
