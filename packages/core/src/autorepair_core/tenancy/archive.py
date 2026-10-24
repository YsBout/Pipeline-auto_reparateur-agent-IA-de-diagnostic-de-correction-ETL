"""Copie du journal d'audit vers un stockage objet verrouillé en écriture (chapitre 7, F-33).

Le journal est exporté par lots, en JSON par lignes, empreintes comprises. Chaque lot reprend
la chaîne là où le précédent s'arrête : si l'empreinte ne concorde pas, rien n'est copié et
l'altération reste visible. Le stockage cible garde chaque objet 5 ans sans modification
possible (S3 Object Lock en mode COMPLIANCE, compatible AWS, Scaleway, OVH, MinIO).
"""

import base64
import hashlib
import hmac
import itertools
import json
import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote, urlsplit
from uuid import UUID

import httpx
from pydantic import BaseModel

from autorepair_core.config import Settings
from autorepair_core.db import Database, fetch_one

RETENTION = timedelta(days=5 * 365 + 1)
BATCH = 10_000


class ArchiveError(Exception):
    pass


class Archive(Protocol):
    """Dépôt écrit une seule fois. Redéposer un objet identique (reprise après une panne entre
    le dépôt et son enregistrement) réussit ; un contenu différent sous la même clé échoue."""

    name: str

    async def put(self, key: str, data: bytes, retain_until: datetime) -> None: ...


class LocalArchive:
    """Développement : un fichier par lot, écrit une seule fois puis en lecture seule."""

    name = "local"

    def __init__(self, root: Path) -> None:
        self._root = root

    async def put(self, key: str, data: bytes, retain_until: datetime) -> None:
        path = self._root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o444)
        except FileExistsError as exc:
            if path.read_bytes() == data:
                return
            raise ArchiveError(f"objet déjà présent : {key}") from exc
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        path.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)


def _hmac(key: bytes, message: str) -> bytes:
    return hmac.new(key, message.encode(), hashlib.sha256).digest()


def sigv4_authorization(
    *,
    method: str,
    host: str,
    path: str,
    headers: dict[str, str],
    payload_sha256: str,
    access_key: str,
    secret_key: str,
    region: str,
    when: datetime,
    query: str = "",
) -> str:
    """En-tête `Authorization` AWS Signature V4 (service s3). `headers` doit contenir tous les
    en-têtes signés sauf `host`, déjà fourni."""
    date = when.strftime("%Y%m%d")
    signed = {"host": host, **{k.lower(): v.strip() for k, v in headers.items()}}
    names = sorted(signed)
    canonical = "\n".join(
        [
            method,
            path,
            query,
            "".join(f"{name}:{signed[name]}\n" for name in names),
            ";".join(names),
            payload_sha256,
        ]
    )
    scope = f"{date}/{region}/s3/aws4_request"
    to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            when.strftime("%Y%m%dT%H%M%SZ"),
            scope,
            hashlib.sha256(canonical.encode()).hexdigest(),
        ]
    )
    key = _hmac(f"AWS4{secret_key}".encode(), date)
    for part in (region, "s3", "aws4_request"):
        key = _hmac(key, part)
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    return (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
        f"SignedHeaders={';'.join(names)}, Signature={signature}"
    )


class S3ObjectLockArchive:
    """Stockage S3 compatible, compartiment créé avec Object Lock. Chaque objet est déposé en
    mode COMPLIANCE : personne, administrateur du compte compris, ne peut le modifier ni le
    supprimer avant la date de rétention. Un objet existant n'est jamais remplacé."""

    name = "s3"

    def __init__(
        self,
        *,
        endpoint: str,
        bucket: str,
        region: str,
        access_key: str,
        secret_key: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._endpoint = endpoint.rstrip("/")
        self._bucket = bucket
        self._region = region
        self._access_key = access_key
        self._secret_key = secret_key
        self._transport = transport

    async def _send(
        self, method: str, key: str, data: bytes, headers: dict[str, str]
    ) -> httpx.Response:
        now = datetime.now(UTC)
        path = f"/{quote(self._bucket)}/{quote(key)}"
        payload_sha256 = hashlib.sha256(data).hexdigest()
        headers = {
            **headers,
            "x-amz-content-sha256": payload_sha256,
            "x-amz-date": now.strftime("%Y%m%dT%H%M%SZ"),
        }
        headers["authorization"] = sigv4_authorization(
            method=method,
            host=urlsplit(self._endpoint).netloc,
            path=path,
            headers=headers,
            payload_sha256=payload_sha256,
            access_key=self._access_key,
            secret_key=self._secret_key,
            region=self._region,
            when=now,
        )
        async with httpx.AsyncClient(transport=self._transport, timeout=60) as http:
            try:
                return await http.request(
                    method, f"{self._endpoint}{path}", content=data or None, headers=headers
                )
            except httpx.HTTPError as exc:
                raise ArchiveError(f"stockage injoignable : {type(exc).__name__}") from exc

    async def put(self, key: str, data: bytes, retain_until: datetime) -> None:
        response = await self._send(
            "PUT",
            key,
            data,
            {
                "content-md5": base64.b64encode(
                    hashlib.md5(data, usedforsecurity=False).digest()
                ).decode(),
                "content-type": "application/x-ndjson",
                "if-none-match": "*",
                "x-amz-object-lock-mode": "COMPLIANCE",
                "x-amz-object-lock-retain-until-date": retain_until.astimezone(UTC).strftime(
                    "%Y-%m-%dT%H:%M:%SZ"
                ),
            },
        )
        if response.status_code == 412:
            existing = await self._send("GET", key, b"", {})
            if existing.status_code == 200 and existing.content == data:
                return
            raise ArchiveError(f"objet déjà présent : {key}")
        if response.status_code >= 400:
            raise ArchiveError(f"dépôt refusé par le stockage : HTTP {response.status_code}")


def archive_from_settings(settings: Settings) -> Archive | None:
    if settings.audit_archive == "local":
        return LocalArchive(Path(settings.audit_archive_dir))
    if settings.audit_archive == "s3":
        endpoint, bucket = settings.audit_archive_s3_endpoint, settings.audit_archive_s3_bucket
        access, secret = settings.audit_archive_s3_access_key, settings.audit_archive_s3_secret_key
        if not (endpoint and bucket and access and secret):
            raise RuntimeError(
                "copie WORM du journal : AUDIT_ARCHIVE_S3_ENDPOINT, _BUCKET, _ACCESS_KEY et "
                "_SECRET_KEY sont requis"
            )
        return S3ObjectLockArchive(
            endpoint=endpoint,
            bucket=bucket,
            region=settings.audit_archive_s3_region,
            access_key=access.get_secret_value(),
            secret_key=secret.get_secret_value(),
        )
    return None


class ArchiveBatch(BaseModel):
    from_seq: int
    to_seq: int
    object_key: str
    sha256: str
    archive: str
    retain_until: datetime
    archived_at: datetime


def _line(row: dict[str, Any]) -> str:
    return json.dumps(row, default=str, ensure_ascii=False, sort_keys=True) + "\n"


async def archive_tenant(
    db: Database, archive: Archive, tenant_id: UUID, *, batch: int = BATCH
) -> ArchiveBatch | None:
    """Copie le prochain lot d'événements du tenant ; None s'il n'y a rien de nouveau."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "select to_seq, last_hash from app.audit_archives order by to_seq desc limit 1"
        )
        last = await cur.fetchone()
        cur = await conn.execute(
            """
            select seq, created_at, actor_type, actor_id, action, object_type, object_id, data,
                   encode(prev_hash, 'hex') as prev_hash, encode(hash, 'hex') as hash
            from app.audit_events where seq > %s order by seq limit %s
            """,
            (last["to_seq"] if last else 0, batch),
        )
        events = [dict(row) for row in await cur.fetchall()]
    if not events:
        return None
    expected_prev = last["last_hash"] if last else None
    if events[0]["prev_hash"] != expected_prev:
        # La chaîne ne reprend pas sur la dernière copie : le journal a été altéré.
        raise ArchiveError(f"chaîne rompue avant l'événement {events[0]['seq']}")
    for previous, event in itertools.pairwise(events):
        if event["prev_hash"] != previous["hash"] or event["seq"] != previous["seq"] + 1:
            raise ArchiveError(f"chaîne rompue avant l'événement {event['seq']}")

    data = "".join(_line(event) for event in events).encode()
    first, final = events[0]["seq"], events[-1]["seq"]
    key = f"tenants/{tenant_id}/audit/{first:012d}-{final:012d}.ndjson"
    retain_until = datetime.now(UTC) + RETENTION
    await archive.put(key, data, retain_until)
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            """
            insert into app.audit_archives
              (tenant_id, from_seq, to_seq, object_key, sha256, last_hash, archive, retain_until)
            values (app.current_tenant_id(), %s, %s, %s, %s, %s, %s, %s)
            returning from_seq, to_seq, object_key, sha256, archive, retain_until, archived_at
            """,
            (
                first,
                final,
                key,
                hashlib.sha256(data).hexdigest(),
                events[-1]["hash"],
                archive.name,
                retain_until,
            ),
        )
        return ArchiveBatch.model_validate(await fetch_one(cur))


async def archive_all(db: Database, archive: Archive, limit: int = 500) -> dict[str, int]:
    """Tâche planifiée : copie les nouveaux événements de chaque tenant, lot par lot."""
    async with db.anonymous() as conn:
        cur = await conn.execute(
            "select tenant_id from app.tenants_with_unarchived_audit(%s)", (limit,)
        )
        tenants = [row["tenant_id"] for row in await cur.fetchall()]
    copied = failed = 0
    for tenant_id in tenants:
        try:
            while await archive_tenant(db, archive, tenant_id) is not None:
                copied += 1
        except ArchiveError:
            failed += 1
    return {"lots": copied, "echecs": failed}


async def list_archives(db: Database, tenant_id: UUID, user_id: UUID) -> list[ArchiveBatch]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select from_seq, to_seq, object_key, sha256, archive, retain_until, archived_at "
            "from app.audit_archives order by from_seq desc limit 500"
        )
        return [ArchiveBatch.model_validate(row) for row in await cur.fetchall()]
