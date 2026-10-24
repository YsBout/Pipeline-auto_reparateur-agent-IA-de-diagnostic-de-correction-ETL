"""Source de fichiers en lecture seule : stockage objet compatible S3 (F-07).

L'agent lit les premiers octets des fichiers cités par l'échec (chemin `s3://…` ou nom de
fichier de données dans la trace), pour diagnostiquer et tester un correctif d'encodage comme
si le webhook les avait transmis. Lecture seule : seules des requêtes GET partent, toujours
sous le préfixe configuré, et l'agent ne lit jamais plus d'un mégaoctet par fichier. Une clé
d'accès limitée à la lecture de ce préfixe reste recommandée.
"""

import re
from pathlib import PurePosixPath
from typing import Annotated

import httpx
from pydantic import BaseModel, StringConstraints, field_validator

from autorepair_core.aws import object_path, s3_request
from autorepair_core.sandbox.job import MAX_FILE_BYTES, MAX_SAMPLE_FILES

DATA_SUFFIXES = (".csv", ".tsv", ".txt", ".dat", ".json", ".jsonl", ".ndjson", ".xml")
_S3_URL = re.compile(r"s3a?://(?P<bucket>[a-z0-9][a-z0-9.-]{1,61}[a-z0-9])/(?P<key>[^\s'\"`)]+)")
_FILE_NAME = re.compile(
    r"(?P<path>[\w.\-/\\]*?(?P<name>[\w.\-]+(?:" + "|".join(map(re.escape, DATA_SUFFIXES)) + r")))"
    r"(?![\w.])",
    re.IGNORECASE,
)


class FileSourceError(Exception):
    pass


class S3FilesConfig(BaseModel):
    endpoint: Annotated[str, StringConstraints(max_length=300, pattern=r"^https://[^/?#]+/?$")]
    bucket: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")]
    region: Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]{2,40}$")] = "us-east-1"
    # Les fichiers sont cherchés sous ce préfixe, et nulle part ailleurs.
    prefix: Annotated[str, StringConstraints(max_length=500)] = ""
    access_key_id: Annotated[str, StringConstraints(min_length=1, max_length=200)]

    @field_validator("prefix")
    @classmethod
    def _normalized(cls, value: str) -> str:
        value = value.strip().strip("/")
        if any(part in {"", ".", ".."} for part in value.split("/")) and value:
            raise ValueError("préfixe invalide")
        return f"{value}/" if value else ""


def _safe_key(key: str) -> bool:
    return (
        0 < len(key) <= 1024
        and not any(ord(c) < 32 for c in key)
        and all(part not in {"", ".", ".."} for part in key.split("/"))
    )


def file_references(text: str, config: S3FilesConfig, limit: int = MAX_SAMPLE_FILES) -> list[str]:
    """Clés à lire : URL `s3://` du compartiment configuré sous le préfixe, puis noms de
    fichiers de données cités par l'erreur, cherchés directement sous le préfixe."""
    keys: list[str] = []
    for match in _S3_URL.finditer(text):
        key = match["key"].rstrip(".,;:")
        if match["bucket"] == config.bucket and key.startswith(config.prefix) and _safe_key(key):
            keys.append(key)
    for match in _FILE_NAME.finditer(_S3_URL.sub(" ", text)):
        key = f"{config.prefix}{PurePosixPath(match['name']).name}"
        if _safe_key(key):
            keys.append(key)
    return list(dict.fromkeys(keys))[:limit]


class S3FileSource:
    def __init__(
        self,
        config: S3FilesConfig,
        secret: str | None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not secret:
            raise FileSourceError("clé secrète d'accès manquante")
        self._config = config
        self._secret = secret
        self._transport = transport

    async def _get(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
    ) -> httpx.Response:
        try:
            return await s3_request(
                endpoint=self._config.endpoint,
                region=self._config.region,
                access_key=self._config.access_key_id,
                secret_key=self._secret,
                method="GET",
                path=path,
                headers=headers,
                params=params,
                transport=self._transport,
                max_body=MAX_FILE_BYTES,
            )
        except httpx.HTTPError as exc:
            raise FileSourceError(f"stockage injoignable : {type(exc).__name__}") from exc

    async def check(self) -> None:
        """Sonde de santé : lister une clé sous le préfixe prouve l'accès en lecture."""
        response = await self._get(
            object_path(self._config.bucket),
            params={"list-type": "2", "max-keys": "1", "prefix": self._config.prefix},
        )
        if response.status_code >= 400:
            raise FileSourceError(f"accès refusé par le stockage : HTTP {response.status_code}")

    async def read(self, keys: list[str]) -> dict[str, bytes]:
        """Premiers octets de chaque fichier trouvé (nom court -> octets) ; un fichier absent
        est ignoré, un refus d'accès remonte."""
        found: dict[str, bytes] = {}
        for key in keys[:MAX_SAMPLE_FILES]:
            if not key.startswith(self._config.prefix) or not _safe_key(key):
                continue
            response = await self._get(
                object_path(self._config.bucket, key),
                headers={"range": f"bytes=0-{MAX_FILE_BYTES - 1}"},
            )
            if response.status_code == 404:
                continue
            if response.status_code >= 400:
                raise FileSourceError(
                    f"lecture refusée par le stockage : HTTP {response.status_code}"
                )
            content = response.content
            if content:
                found[PurePosixPath(key).name[:200]] = content
        return found
