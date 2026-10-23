"""Fournisseurs de clé maître pour le chiffrement par enveloppe."""

import base64
import hashlib
import os
from typing import Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from autorepair_core.config import Settings

_NONCE_SIZE = 12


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


def key_provider_from_settings(settings: Settings) -> KeyProvider:
    if settings.is_production:
        raise RuntimeError("aucun fournisseur KMS configuré pour la production")
    if settings.secrets_master_key is None:
        raise RuntimeError("SECRETS_MASTER_KEY manquante : lancer `make setup`")
    return LocalKeyProvider(base64.b64decode(settings.secrets_master_key.get_secret_value()))
