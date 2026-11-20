import psycopg
import pytest
from core_factories import make_tenant, make_user
from psycopg import errors

from autorepair_core.db import Database
from autorepair_core.tenancy import audit, service
from autorepair_core.tenancy.models import Actor


async def test_events_are_chained(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    invitee = await make_user(db)
    _, token = await service.create_invitation(db, tid, owner, invitee.email, "reader")
    await service.accept_invitation(db, invitee.id, token)

    events = await audit.list_events(db, tid, owner)

    assert [e.action for e in events] == [
        "tenant.created",
        "invitation.created",
        "membership.created",
    ]
    assert [e.seq for e in events] == [1, 2, 3]
    assert "token" not in str([e.data for e in events])
    assert await audit.verify_chain(db, tid) is None
    newest = await audit.list_events(db, tid, owner, newest_first=True, limit=2)
    assert [e.seq for e in newest] == [3, 2]
    older = await audit.list_events(db, tid, owner, newest_first=True, before_seq=2)
    assert [e.seq for e in older] == [1]


async def test_events_cannot_be_modified_or_deleted(db: Database) -> None:
    created = await make_tenant(db)
    for sql in ("update app.audit_events set action = 'x.y'", "delete from app.audit_events"):
        with pytest.raises(errors.InsufficientPrivilege):
            async with db.tenant(created.tenant.id, created.owner.id) as conn:
                await conn.execute(sql)


async def test_chain_detects_tampering(db: Database, admin_url: str) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id
    async with db.tenant(tid) as conn:
        await audit.record(conn, Actor(type="system"), "policy.updated", "policy", "p1")
        await audit.record(conn, Actor(type="system"), "policy.updated", "policy", "p2")

    # Altération directe en base par un superutilisateur, triggers désactivés.
    with psycopg.connect(admin_url) as conn:
        conn.execute("alter table app.audit_events disable trigger audit_events_immutable")
        conn.execute(
            'update app.audit_events set data = \'{"slug": "falsifié"}\' '
            "where tenant_id = %s and seq = 1",
            (tid,),
        )
        conn.execute("alter table app.audit_events enable trigger audit_events_immutable")

    assert await audit.verify_chain(db, tid) == 1


async def test_chains_are_independent_per_tenant(db: Database) -> None:
    a, b = await make_tenant(db), await make_tenant(db)
    assert [e.seq for e in await audit.list_events(db, a.tenant.id, a.owner.id)] == [1]
    assert [e.seq for e in await audit.list_events(db, b.tenant.id, b.owner.id)] == [1]
