"""Fournisseurs de clé maître pour le chiffrement par enveloppe.

La clé de données de chaque tenant (AES-256) est chiffrée par une clé maître qui ne quitte
jamais le fournisseur : AWS KMS en préproduction et en production, une clé locale en
développement et dans les tests.
"""

import base64
import hashlib
import json
import os
import time
from datetime import UTC, datetime
from typing import Protocol

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from autorepair_core.aws import sigv4_authorization
from autorepair_core.config import Settings

_NONCE_SIZE = 12


class KeyProviderError(RuntimeError):
    """Le fournisseur de clé a refusé ou n'a pas répondu ; aucun secret n'est lisible."""


class KeyProvider(Protocol):
    """Chiffre et déchiffre les clés de données des tenants avec une clé maître."""

    name: str
    key_ref: str

    def wrap(self, data_key: bytes, context: bytes) -> bytes: ...

    def unwrap(self, wrapped: bytes, context: bytes) -> bytes: ...


class LocalKeyProvider:
    """Clé maître lue dans la configuration. Développement et tests seulement.

    En production, un fournisseur KMS du cloud (choisi avec l'hébergeur) la remplace.
    """

    name = "local"

    def __init__(self, master_key: bytes) -> None:
        if len(master_key) != 32:
            raise ValueError("la clé maître doit faire 32 octets (AES-256)")
        self._aead = AESGCM(master_key)
        # Empreinte publique de la clé : permet de détecter une clé maître changée.
        self.key_ref = "local:" + hashlib.sha256(master_key).hexdigest()[:16]

    def wrap(self, data_key: bytes, context: bytes) -> bytes:
        nonce = os.urandom(_NONCE_SIZE)
        return nonce + self._aead.encrypt(nonce, data_key, context)

    def unwrap(self, wrapped: bytes, context: bytes) -> bytes:
        return self._aead.decrypt(wrapped[:_NONCE_SIZE], wrapped[_NONCE_SIZE:], context)


class AwsKmsKeyProvider:
    """Clé maître AWS KMS (clé symétrique). Les clés de données des tenants sont chiffrées
    par KMS (`Encrypt`, `Decrypt`), avec un contexte de chiffrement qui lie chaque chiffré à son
    tenant et à sa version : un chiffré déplacé vers un autre tenant ne se déchiffre pas, et
    chaque appel figure dans CloudTrail avec ce contexte.

    Droits IAM nécessaires sur la clé, et rien d'autre : `kms:Encrypt` et `kms:Decrypt`.
    """

    name = "aws-kms"
    RETRIES = 3

    def __init__(
        self,
        *,
        key_id: str,
        region: str,
        access_key: str,
        secret_key: str,
        session_token: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not key_id:
            raise ValueError("identifiant de clé KMS manquant")
        self._key_id = key_id
        self._region = region
        self._access_key = access_key
        self._secret_key = secret_key
        self._session_token = session_token
        self._endpoint = f"https://kms.{region}.amazonaws.com"
        self._http = httpx.Client(transport=transport, timeout=10)
        self.key_ref = f"aws-kms:{region}:{key_id}"

    def _call(self, action: str, body: dict[str, object]) -> dict[str, object]:
        payload = json.dumps(body).encode()
        payload_sha256 = hashlib.sha256(payload).hexdigest()
        last_error = "aucune réponse"
        for attempt in range(self.RETRIES):
            now = datetime.now(UTC)
            headers = {
                "content-type": "application/x-amz-json-1.1",
                "x-amz-target": f"TrentService.{action}",
                "x-amz-date": now.strftime("%Y%m%dT%H%M%SZ"),
            }
            if self._session_token:
                headers["x-amz-security-token"] = self._session_token
            headers["authorization"] = sigv4_authorization(
                method="POST",
                host=f"kms.{self._region}.amazonaws.com",
                path="/",
                headers=headers,
                payload_sha256=payload_sha256,
                access_key=self._access_key,
                secret_key=self._secret_key,
                region=self._region,
                when=now,
                service="kms",
            )
            try:
                response = self._http.post(f"{self._endpoint}/", content=payload, headers=headers)
            except httpx.HTTPError as exc:
                last_error = f"KMS injoignable : {type(exc).__name__}"
            else:
                if response.status_code < 400:
                    result: dict[str, object] = response.json()
                    return result
                # Le type d'erreur (AccessDenied, InvalidCiphertext…) sans le message complet.
                kind = str(response.headers.get("x-amzn-errortype", "")).split(":")[0]
                last_error = f"KMS {action} refusé : HTTP {response.status_code} {kind}".strip()
                if response.status_code != 429 and response.status_code < 500:
                    break  # erreur définitive : droits, clé, chiffré invalide
            time.sleep(0.2 * (attempt + 1))
        raise KeyProviderError(last_error)

    def _context(self, context: bytes) -> dict[str, str]:
        return {"autorepair": context.decode()}

    def wrap(self, data_key: bytes, context: bytes) -> bytes:
        result = self._call(
            "Encrypt",
            {
                "KeyId": self._key_id,
                "Plaintext": base64.b64encode(data_key).decode(),
                "EncryptionContext": self._context(context),
            },
        )
        return base64.b64decode(str(result["CiphertextBlob"]))

    def unwrap(self, wrapped: bytes, context: bytes) -> bytes:
        result = self._call(
            "Decrypt",
            {
                # Imposer la clé attendue : KMS refuse un chiffré produit par une autre clé.
                "KeyId": self._key_id,
                "CiphertextBlob": base64.b64encode(wrapped).decode(),
                "EncryptionContext": self._context(context),
            },
        )
        return base64.b64decode(str(result["Plaintext"]))


def key_provider_from_settings(settings: Settings) -> KeyProvider:
    if settings.kms_provider == "aws":
        access, secret = settings.aws_access_key_id, settings.aws_secret_access_key
        if not settings.aws_kms_key_id or not access or secret is None:
            raise RuntimeError(
                "AWS KMS : AWS_KMS_KEY_ID, AWS_ACCESS_KEY_ID et AWS_SECRET_ACCESS_KEY sont requis"
            )
        token = settings.aws_session_token
        return AwsKmsKeyProvider(
            key_id=settings.aws_kms_key_id,
            region=settings.aws_region,
            access_key=access,
            secret_key=secret.get_secret_value(),
            session_token=token.get_secret_value() if token else None,
        )
    if settings.is_production:
        raise RuntimeError("en production, la clé maître doit venir d'AWS KMS : KMS_PROVIDER=aws")
    if settings.secrets_master_key is None:
        raise RuntimeError(
            "SECRETS_MASTER_KEY manquante : relancer install.cmd "
            "(ou `uv run python scripts/configure.py`)"
        )
    return LocalKeyProvider(base64.b64decode(settings.secrets_master_key.get_secret_value()))
