"""Passage de la clé maître locale à un autre fournisseur, sans toucher aux secrets."""

import os

import psycopg
import pytest
from core_factories import make_tenant

from autorepair_core.db import Database
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.secrets.rewrap import RewrapError, rewrap_keys
from autorepair_core.secrets.store import KeyProviderMismatchError
from autorepair_core.tenancy.models import Actor


async def test_keys_move_to_the_target_provider(db: Database, admin_url: str) -> None:
    old, new = LocalKeyProvider(os.urandom(32)), LocalKeyProvider(os.urandom(32))
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    await SecretStore(db, old).put(tid, actor, "llm.cle", "sk-secret")
    await SecretStore(db, old).rotate_key(tid, actor)  # deux versions de clé

    with psycopg.connect(admin_url) as conn:
        simulated = rewrap_keys(conn, old, new, dry_run=True, tenant_ids=[tid])
    assert simulated.rewrapped == 2
    assert await SecretStore(db, old).get(tid, "llm.cle") == "sk-secret"  # rien d'écrit

    with psycopg.connect(admin_url) as conn:
        report = rewrap_keys(conn, old, new, dry_run=False, tenant_ids=[tid])
    assert (report.rewrapped, report.already_on_target) == (2, 0)
    assert await SecretStore(db, new).get(tid, "llm.cle") == "sk-secret"
    with pytest.raises(KeyProviderMismatchError):
        await SecretStore(db, old).get(tid, "llm.cle")

    with psycopg.connect(admin_url) as conn:
        again = rewrap_keys(conn, old, new, dry_run=True, tenant_ids=[tid])
    assert (again.rewrapped, again.already_on_target) == (0, 2)


async def test_a_third_provider_stops_everything(db: Database, admin_url: str) -> None:
    old, new, other = (LocalKeyProvider(os.urandom(32)) for _ in range(3))
    first, second = await make_tenant(db), await make_tenant(db)
    await SecretStore(db, old).put(first.tenant.id, Actor(type="system"), "a", "1")
    await SecretStore(db, other).put(second.tenant.id, Actor(type="system"), "b", "2")

    with psycopg.connect(admin_url) as conn, pytest.raises(RewrapError, match="autre fournisseur"):
        rewrap_keys(conn, old, new, dry_run=False, tenant_ids=[first.tenant.id, second.tenant.id])
    # Tout ou rien : la clé du premier tenant n'a pas bougé.
    assert await SecretStore(db, old).get(first.tenant.id, "a") == "1"
