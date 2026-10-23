from datetime import timedelta

import psycopg
import pytest
from core_factories import make_tenant, make_user

from autorepair_core.db import Database
from autorepair_core.tenancy import audit, service
from autorepair_core.tenancy import service_accounts as sa
from autorepair_core.tenancy.errors import NameTakenError, RoleEscalationError
from autorepair_core.tenancy.permissions import Permission

INGEST = frozenset({Permission.EVENTS_INGEST})


async def test_key_lifecycle(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id

    account = await sa.create_service_account(db, tid, owner, "airflow-prod", INGEST)
    key, raw = await sa.create_api_key(db, tid, owner, account.id, timedelta(days=30))
    assert raw.startswith(f"ark_{key.prefix}_")

    principal = await sa.authenticate(db, raw)
    assert principal is not None
    assert principal.tenant_id == tid
    assert principal.can(Permission.EVENTS_INGEST)
    assert not principal.can(Permission.FIXES_APPROVE)

    [listed] = await sa.list_api_keys(db, tid, owner, account.id)
    assert listed.last_used_at is not None

    assert await sa.revoke_api_key(db, tid, owner, key.id)
    assert await sa.authenticate(db, raw) is None

    actions = [e.action for e in await audit.list_events(db, tid, owner)]
    assert actions[-3:] == ["service_account.created", "api_key.created", "api_key.revoked"]


@pytest.mark.parametrize(
    "mangle",
    [
        lambda raw: raw[:-1] + ("A" if raw[-1] != "A" else "B"),
        lambda raw: raw.replace("ark_", "xyz_"),
        lambda raw: "ark_000000000000_" + raw.split("_", 2)[2],
        lambda raw: "",
    ],
    ids=["secret-modifié", "mauvais-préfixe", "préfixe-inconnu", "vide"],
)
async def test_tampered_keys_are_rejected(db: Database, mangle: object) -> None:
    created = await make_tenant(db)
    account = await sa.create_service_account(db, created.tenant.id, created.owner.id, "ci", INGEST)
    _, raw = await sa.create_api_key(
        db, created.tenant.id, created.owner.id, account.id, timedelta(days=1)
    )
    assert await sa.authenticate(db, mangle(raw)) is None  # type: ignore[operator]


async def test_expired_key_is_rejected(db: Database, admin_url: str) -> None:
    created = await make_tenant(db)
    account = await sa.create_service_account(db, created.tenant.id, created.owner.id, "ci", INGEST)
    key, raw = await sa.create_api_key(
        db, created.tenant.id, created.owner.id, account.id, timedelta(days=1)
    )
    with psycopg.connect(admin_url) as conn:
        conn.execute(
            "update app.api_keys set expires_at = now() - interval '1 second' where id = %s",
            (key.id,),
        )
    assert await sa.authenticate(db, raw) is None


async def test_disabling_account_revokes_its_keys(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    account = await sa.create_service_account(db, tid, owner, "ci", INGEST)
    _, raw = await sa.create_api_key(db, tid, owner, account.id, timedelta(days=1))

    await sa.disable_service_account(db, tid, owner, account.id)

    assert await sa.authenticate(db, raw) is None
    [key] = await sa.list_api_keys(db, tid, owner, account.id)
    assert key.revoked_at is not None


async def test_ttl_is_bounded(db: Database) -> None:
    created = await make_tenant(db)
    account = await sa.create_service_account(db, created.tenant.id, created.owner.id, "ci", INGEST)
    for ttl in (timedelta(0), timedelta(days=366)):
        with pytest.raises(ValueError):
            await sa.create_api_key(db, created.tenant.id, created.owner.id, account.id, ttl)


async def test_account_cannot_exceed_creator_permissions(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    admin = await make_user(db)
    _, token = await service.create_invitation(db, tid, owner, admin.email, "admin")
    await service.accept_invitation(db, admin.id, token)

    with pytest.raises(RoleEscalationError):
        await sa.create_service_account(
            db, tid, admin.id, "facturation", frozenset({Permission.BILLING_MANAGE})
        )
    await sa.create_service_account(db, tid, admin.id, "ingestion", INGEST)
    with pytest.raises(NameTakenError):
        await sa.create_service_account(db, tid, admin.id, "ingestion", INGEST)


async def test_key_of_one_tenant_never_resolves_to_another(db: Database) -> None:
    a, b = await make_tenant(db), await make_tenant(db)
    account = await sa.create_service_account(db, a.tenant.id, a.owner.id, "ci", INGEST)
    _, raw = await sa.create_api_key(db, a.tenant.id, a.owner.id, account.id, timedelta(days=1))

    principal = await sa.authenticate(db, raw)
    assert principal is not None and principal.tenant_id == a.tenant.id
    assert await sa.list_service_accounts(db, b.tenant.id, b.owner.id) == []
