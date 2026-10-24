"""Coffre de secrets par tenant (chiffrement par enveloppe, AES-256-GCM).

Les valeurs ne sortent jamais par l'API : seuls les workers les lisent, au moment
d'appeler un fournisseur LLM ou un connecteur.
"""

import asyncio
import hashlib
import os
import time
from datetime import datetime
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel

from autorepair_core.db import Connection, Database
from autorepair_core.secrets.keys import KeyProvider
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

_NONCE_SIZE = 12
# Clés de données déchiffrées gardées en mémoire : évite un appel KMS par secret lu.
KEY_CACHE_SECONDS = 300
KEY_CACHE_SIZE = 1000


class SecretNotFoundError(Exception):
    pass


class SecretMetadata(BaseModel):
    name: str
    key_version: int
    updated_at: datetime


def _key_context(tenant_id: UUID, version: int) -> bytes:
    return f"tenant-key:{tenant_id}:{version}".encode()


def _secret_context(tenant_id: UUID, name: str, version: int) -> bytes:
    # Lie le chiffré à son tenant et à son nom : un chiffré déplacé ne se déchiffre pas.
    return f"secret:{tenant_id}:{name}:{version}".encode()


class KeyProviderMismatchError(RuntimeError):
    """La clé du tenant a été chiffrée par un autre fournisseur que celui configuré."""


class SecretStore:
    def __init__(self, db: Database, provider: KeyProvider) -> None:
        self._db = db
        self._provider = provider
        self._keys: dict[tuple[UUID, int, bytes], tuple[float, bytes]] = {}

    async def _unwrap(
        self, tenant_id: UUID, version: int, wrapped: bytes, provider: str, key_ref: str
    ) -> bytes:
        if (provider, key_ref) != (self._provider.name, self._provider.key_ref):
            raise KeyProviderMismatchError(
                f"clé du tenant chiffrée par {provider} ({key_ref}), fournisseur configuré : "
                f"{self._provider.name} ({self._provider.key_ref})"
            )
        cached = self._keys.get((tenant_id, version, hashlib.sha256(wrapped).digest()))
        if cached and cached[0] > time.monotonic():
            return cached[1]
        # Appel réseau possible (KMS) : hors de la boucle d'événements.
        data_key = await asyncio.to_thread(
            self._provider.unwrap, wrapped, _key_context(tenant_id, version)
        )
        self._remember(tenant_id, version, wrapped, data_key)
        return data_key

    def _remember(self, tenant_id: UUID, version: int, wrapped: bytes, data_key: bytes) -> None:
        if len(self._keys) >= KEY_CACHE_SIZE:
            self._keys.clear()
        self._keys[(tenant_id, version, hashlib.sha256(wrapped).digest())] = (
            time.monotonic() + KEY_CACHE_SECONDS,
            data_key,
        )

    async def put(self, tenant_id: UUID, actor: Actor, name: str, value: str) -> None:
        async with self._db.tenant(tenant_id, actor.id) as conn:
            version, data_key = await self._active_key(conn, tenant_id)
            nonce, ciphertext = _encrypt(data_key, value, _secret_context(tenant_id, name, version))
            await conn.execute(
                """
                insert into app.secrets (tenant_id, name, key_version, nonce, ciphertext)
                values (app.current_tenant_id(), %s, %s, %s, %s)
                on conflict (tenant_id, name) do update
                  set key_version = excluded.key_version, nonce = excluded.nonce,
                      ciphertext = excluded.ciphertext, updated_at = now()
                """,
                (name, version, nonce, ciphertext),
            )
            await audit.record(conn, actor, "secret.written", "secret", name)

    async def get(self, tenant_id: UUID, name: str) -> str:
        async with self._db.tenant(tenant_id) as conn:
            cur = await conn.execute(
                """
                select s.key_version, s.nonce, s.ciphertext, k.wrapped_key, k.provider,
                       k.key_ref
                from app.secrets s
                join app.tenant_keys k
                  on k.tenant_id = s.tenant_id and k.version = s.key_version
                where s.name = %s
                """,
                (name,),
            )
            row = await cur.fetchone()
        if row is None:
            raise SecretNotFoundError(name)
        version = row["key_version"]
        data_key = await self._unwrap(
            tenant_id, version, row["wrapped_key"], row["provider"], row["key_ref"]
        )
        return _decrypt(
            data_key, row["nonce"], row["ciphertext"], _secret_context(tenant_id, name, version)
        )

    async def list(self, tenant_id: UUID, user_id: UUID) -> list[SecretMetadata]:
        async with self._db.tenant(tenant_id, user_id) as conn:
            cur = await conn.execute(
                "select name, key_version, updated_at from app.secrets order by name"
            )
            return [SecretMetadata.model_validate(row) for row in await cur.fetchall()]

    async def delete(self, tenant_id: UUID, actor: Actor, name: str) -> bool:
        async with self._db.tenant(tenant_id, actor.id) as conn:
            cur = await conn.execute("delete from app.secrets where name = %s", (name,))
            if cur.rowcount:
                await audit.record(conn, actor, "secret.deleted", "secret", name)
            return cur.rowcount > 0

    async def rotate_key(self, tenant_id: UUID, actor: Actor) -> int:
        """Nouvelle clé de données pour le tenant ; tous ses secrets sont rechiffrés avec elle."""
        async with self._db.tenant(tenant_id, actor.id) as conn:
            old_version, old_key = await self._active_key(conn, tenant_id)
            await conn.execute(
                "update app.tenant_keys set retired_at = now() where version = %s", (old_version,)
            )
            new_version, new_key = await self._create_key(conn, tenant_id, old_version + 1)

            cur = await conn.execute(
                "select name, nonce, ciphertext from app.secrets where key_version = %s for update",
                (old_version,),
            )
            for row in await cur.fetchall():
                name = row["name"]
                value = _decrypt(
                    old_key,
                    row["nonce"],
                    row["ciphertext"],
                    _secret_context(tenant_id, name, old_version),
                )
                nonce, ciphertext = _encrypt(
                    new_key, value, _secret_context(tenant_id, name, new_version)
                )
                await conn.execute(
                    "update app.secrets set key_version = %s, nonce = %s, ciphertext = %s, "
                    "updated_at = now() where name = %s",
                    (new_version, nonce, ciphertext, name),
                )
            await audit.record(
                conn,
                actor,
                "tenant_key.rotated",
                "tenant_key",
                new_version,
                {"previous_version": old_version},
            )
        return new_version

    async def _active_key(self, conn: Connection, tenant_id: UUID) -> tuple[int, bytes]:
        # Verrou : deux premières écritures simultanées ne créent pas deux clés actives.
        await conn.execute(
            "select pg_advisory_xact_lock(hashtextextended('tenant-key:' || %s::text, 0))",
            (tenant_id,),
        )
        cur = await conn.execute(
            "select version, wrapped_key, provider, key_ref from app.tenant_keys "
            "where retired_at is null"
        )
        row = await cur.fetchone()
        if row is None:
            return await self._create_key(conn, tenant_id, 1)
        version: int = row["version"]
        return version, await self._unwrap(
            tenant_id, version, row["wrapped_key"], row["provider"], row["key_ref"]
        )

    async def _create_key(
        self, conn: Connection, tenant_id: UUID, version: int
    ) -> tuple[int, bytes]:
        data_key = AESGCM.generate_key(bit_length=256)
        wrapped = await asyncio.to_thread(
            self._provider.wrap, data_key, _key_context(tenant_id, version)
        )
        self._remember(tenant_id, version, wrapped, data_key)
        await conn.execute(
            """
            insert into app.tenant_keys (tenant_id, version, provider, key_ref, wrapped_key)
            values (app.current_tenant_id(), %s, %s, %s, %s)
            """,
            (version, self._provider.name, self._provider.key_ref, wrapped),
        )
        return version, data_key


def _encrypt(data_key: bytes, value: str, context: bytes) -> tuple[bytes, bytes]:
    nonce = os.urandom(_NONCE_SIZE)
    return nonce, AESGCM(data_key).encrypt(nonce, value.encode(), context)


def _decrypt(data_key: bytes, nonce: bytes, ciphertext: bytes, context: bytes) -> str:
    return AESGCM(data_key).decrypt(nonce, ciphertext, context).decode()
