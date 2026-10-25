import base64
import json
import os
from uuid import uuid4

import httpx
import psycopg
import pytest
from core_factories import make_tenant
from cryptography.exceptions import InvalidTag

from autorepair_core import Environment, Settings
from autorepair_core.db import Database
from autorepair_core.secrets import (
    AwsKmsKeyProvider,
    KeyProviderError,
    KeyProviderMismatchError,
    LocalKeyProvider,
    SecretNotFoundError,
    SecretStore,
    key_provider_from_settings,
)
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

VALUE = "sk-test-1234567890-valeur-tres-confidentielle"


@pytest.fixture
def provider() -> LocalKeyProvider:
    return LocalKeyProvider(os.urandom(32))


@pytest.fixture
def store(db: Database, provider: LocalKeyProvider) -> SecretStore:
    return SecretStore(db, provider)


async def test_roundtrip_and_metadata(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)

    await store.put(tid, actor, "llm.openai", VALUE)
    assert await store.get(tid, "llm.openai") == VALUE

    await store.put(tid, actor, "llm.openai", "nouvelle-valeur")
    assert await store.get(tid, "llm.openai") == "nouvelle-valeur"

    listed = await store.list(tid, created.owner.id)
    assert [(s.name, s.key_version) for s in listed] == [("llm.openai", 1)]

    assert await store.delete(tid, actor, "llm.openai")
    with pytest.raises(SecretNotFoundError):
        await store.get(tid, "llm.openai")

    actions = [e.action for e in await audit.list_events(db, tid, created.owner.id)]
    assert actions[1:] == ["secret.written", "secret.written", "secret.deleted"]


async def test_nothing_in_clear_in_database(
    db: Database, store: SecretStore, admin_url: str
) -> None:
    created = await make_tenant(db)
    await store.put(created.tenant.id, Actor(type="system"), "connector.airflow", VALUE)

    with psycopg.connect(admin_url) as conn:
        dump = conn.execute(
            "select string_agg(t::text, ' ') from (select * from app.secrets) t"
        ).fetchone()
        events = conn.execute("select string_agg(data::text, ' ') from app.audit_events").fetchone()
    assert dump is not None and VALUE not in str(dump[0])
    assert events is not None and VALUE not in str(events[0])


async def test_tenants_have_distinct_keys_and_cannot_read_each_other(
    db: Database, store: SecretStore, admin_url: str
) -> None:
    a, b = await make_tenant(db), await make_tenant(db)
    await store.put(a.tenant.id, Actor(type="system"), "llm.key", "valeur-a")
    await store.put(b.tenant.id, Actor(type="system"), "llm.key", "valeur-b")

    with psycopg.connect(admin_url) as conn:
        keys = conn.execute(
            "select wrapped_key from app.tenant_keys where tenant_id = any(%s)",
            ([a.tenant.id, b.tenant.id],),
        ).fetchall()
    assert len({k[0] for k in keys}) == 2

    # Même nom, autre tenant : la RLS ne renvoie que le secret du tenant demandé.
    assert await store.get(a.tenant.id, "llm.key") == "valeur-a"
    assert await store.get(b.tenant.id, "llm.key") == "valeur-b"


async def test_ciphertext_moved_to_another_tenant_does_not_decrypt(
    db: Database, store: SecretStore, admin_url: str
) -> None:
    a, b = await make_tenant(db), await make_tenant(db)
    await store.put(a.tenant.id, Actor(type="system"), "llm.key", "valeur-a")
    await store.put(b.tenant.id, Actor(type="system"), "llm.key", "valeur-b")

    # Un attaquant avec accès à la base recopie le chiffré de A chez B.
    with psycopg.connect(admin_url) as conn:
        conn.execute(
            """
            update app.secrets b set nonce = a.nonce, ciphertext = a.ciphertext
            from app.secrets a
            where a.tenant_id = %s and b.tenant_id = %s and a.name = b.name
            """,
            (a.tenant.id, b.tenant.id),
        )
    with pytest.raises(InvalidTag):
        await store.get(b.tenant.id, "llm.key")


async def test_rotation_reencrypts_everything(
    db: Database, store: SecretStore, admin_url: str
) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    await store.put(tid, actor, "llm.one", "un")
    await store.put(tid, actor, "llm.two", "deux")

    assert await store.rotate_key(tid, actor) == 2

    assert await store.get(tid, "llm.one") == "un"
    assert await store.get(tid, "llm.two") == "deux"
    assert {s.key_version for s in await store.list(tid, created.owner.id)} == {2}
    with psycopg.connect(admin_url) as conn:
        versions = conn.execute(
            "select version, retired_at is not null from app.tenant_keys "
            "where tenant_id = %s order by version",
            (tid,),
        ).fetchall()
    assert versions == [(1, True), (2, False)]


async def test_wrong_master_key_cannot_decrypt(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    await store.put(created.tenant.id, Actor(type="system"), "llm.key", VALUE)

    other = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    # Détecté avant même le déchiffrement : l'empreinte de la clé maître ne correspond pas.
    with pytest.raises(KeyProviderMismatchError, match="local:"):
        await other.get(created.tenant.id, "llm.key")


async def test_without_tenant_context_secret_is_invisible(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    await store.put(created.tenant.id, Actor(type="system"), "llm.key", VALUE)
    with pytest.raises(SecretNotFoundError):
        await store.get(uuid4(), "llm.key")


def test_local_provider_is_refused_in_production() -> None:
    key = base64.b64encode(os.urandom(32)).decode()
    settings = Settings(_env_file=None, app_env=Environment.PRODUCTION, secrets_master_key=key)
    with pytest.raises(RuntimeError):
        key_provider_from_settings(settings)

    dev = Settings(_env_file=None, secrets_master_key=key)
    assert key_provider_from_settings(dev).name == "local"


def test_master_key_must_be_256_bits() -> None:
    with pytest.raises(ValueError):
        LocalKeyProvider(b"trop-courte")


class FakeKms:
    """Faux AWS KMS : vérifie la signature et le contexte, chiffre réversiblement."""

    def __init__(self, key_id: str = "alias/autorepair") -> None:
        self.key_id = key_id
        self.calls: list[dict[str, object]] = []
        self.fail_next: list[int] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "kms.eu-west-3.amazonaws.com"
        assert "/eu-west-3/kms/aws4_request" in request.headers["authorization"]
        if self.fail_next:
            return httpx.Response(self.fail_next.pop(0), headers={"x-amzn-errortype": "Throttling"})
        action = request.headers["x-amz-target"].removeprefix("TrentService.")
        body = json.loads(request.content)
        self.calls.append({"action": action, **body})
        if body["KeyId"] != self.key_id:
            return httpx.Response(400, headers={"x-amzn-errortype": "NotFoundException"})
        context = json.dumps(body["EncryptionContext"], sort_keys=True).encode()
        if action == "Encrypt":
            blob = base64.b64encode(context + b"|" + base64.b64decode(body["Plaintext"])).decode()
            return httpx.Response(200, json={"CiphertextBlob": blob, "KeyId": self.key_id})
        stored_context, _, plaintext = base64.b64decode(body["CiphertextBlob"]).partition(b"|")
        if stored_context != context:
            return httpx.Response(400, headers={"x-amzn-errortype": "InvalidCiphertextException"})
        return httpx.Response(200, json={"Plaintext": base64.b64encode(plaintext).decode()})


def kms_provider(fake: FakeKms, key_id: str = "alias/autorepair") -> AwsKmsKeyProvider:
    return AwsKmsKeyProvider(
        key_id=key_id, region="eu-west-3", access_key="AKIA", secret_key="secret",
        transport=fake.transport(),
    )  # fmt: skip


async def test_aws_kms_protects_tenant_keys(db: Database) -> None:
    fake = FakeKms()
    store = SecretStore(db, kms_provider(fake))
    created = await make_tenant(db)
    tid = created.tenant.id
    await store.put(tid, Actor(type="system"), "llm.key", VALUE)
    await store.put(tid, Actor(type="system"), "autre", "x")

    assert await store.get(tid, "llm.key") == VALUE
    assert await store.get(tid, "autre") == "x"
    # Une clé de données créée (Encrypt), puis déchiffrée une seule fois grâce au cache.
    assert [c["action"] for c in fake.calls] == ["Encrypt"]
    assert fake.calls[0]["EncryptionContext"] == {"autorepair": f"tenant-key:{tid}:1"}
    cold = SecretStore(db, kms_provider(fake))
    assert await cold.get(tid, "llm.key") == VALUE
    assert [c["action"] for c in fake.calls] == ["Encrypt", "Decrypt"]

    # Une autre clé KMS ne lit rien : refusé avant tout appel, clé de référence différente.
    with pytest.raises(KeyProviderMismatchError, match="aws-kms"):
        await SecretStore(db, kms_provider(fake, "alias/autre")).get(tid, "llm.key")


def test_aws_kms_retries_throttling_then_reports_refusals() -> None:
    fake = FakeKms()
    provider = kms_provider(fake)
    fake.fail_next = [429, 503]
    wrapped = provider.wrap(b"k" * 32, b"tenant-key:t:1")
    assert provider.unwrap(wrapped, b"tenant-key:t:1") == b"k" * 32
    with pytest.raises(KeyProviderError, match="InvalidCiphertextException"):
        provider.unwrap(wrapped, b"tenant-key:autre:1")  # contexte d'un autre tenant
    fake.fail_next = [503, 503, 503]
    with pytest.raises(KeyProviderError, match="HTTP 503"):
        provider.wrap(b"k" * 32, b"tenant-key:t:1")


def test_production_requires_aws_kms() -> None:
    aws = Settings(
        _env_file=None,
        app_env=Environment.PRODUCTION,
        kms_provider="aws",
        aws_kms_key_id="alias/autorepair",
        aws_access_key_id="AKIA",
        aws_secret_access_key="secret",
    )
    assert key_provider_from_settings(aws).name == "aws-kms"
    with pytest.raises(RuntimeError, match="AWS_KMS_KEY_ID"):
        key_provider_from_settings(Settings(_env_file=None, kms_provider="aws"))
