import base64
import os
from uuid import uuid4

import psycopg
import pytest
from core_factories import make_tenant
from cryptography.exceptions import InvalidTag

from autorepair_core import Environment, Settings
from autorepair_core.db import Database
from autorepair_core.secrets import (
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
    with pytest.raises(InvalidTag):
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
