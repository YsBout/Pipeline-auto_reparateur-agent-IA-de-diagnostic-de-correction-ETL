"""Tests d'isolation entre tenants (chapitre 8) : bloquants en intégration continue."""

from uuid import uuid4

import psycopg
import pytest
from core_factories import TenantWithOwner, make_tenant, make_user
from psycopg import errors

from autorepair_core.db import Database
from autorepair_core.tenancy import service

# Tables sans colonne tenant_id, isolées par une politique dédiée.
GLOBAL_TABLES = {"tenants", "users"}


@pytest.fixture
async def tenants(db: Database) -> tuple[TenantWithOwner, TenantWithOwner]:
    a, b = await make_tenant(db), await make_tenant(db)
    await service.create_invitation(db, a.tenant.id, a.owner.id, "invite-a@example.com", "reader")
    await service.create_invitation(db, b.tenant.id, b.owner.id, "invite-b@example.com", "reader")
    return a, b


def _app_tables(admin_url: str) -> list[str]:
    with psycopg.connect(admin_url) as conn:
        rows = conn.execute(
            "select tablename from pg_tables where schemaname = 'app' order by tablename"
        ).fetchall()
    return [row[0] for row in rows]


def test_every_table_is_tenant_isolated(admin_url: str) -> None:
    """Garde-fou pour les futures tables : RLS active et politique fondée sur le tenant."""
    with psycopg.connect(admin_url) as conn:
        rows = conn.execute(
            """
            select c.relname,
                   c.relrowsecurity,
                   exists (select from information_schema.columns col
                           where col.table_schema = 'app' and col.table_name = c.relname
                             and col.column_name = 'tenant_id') as has_tenant_id,
                   coalesce(bool_or(coalesce(p.qual, '') like '%current_tenant_id()%'), false)
                     as has_tenant_policy
            from pg_class c
            join pg_namespace n on n.oid = c.relnamespace and n.nspname = 'app'
            left join pg_policies p on p.schemaname = 'app' and p.tablename = c.relname
            where c.relkind = 'r'
            group by c.relname, c.relrowsecurity
            """
        ).fetchall()

    assert rows
    for table, rls, has_tenant_id, has_tenant_policy in rows:
        assert rls, f"RLS désactivée sur app.{table}"
        assert has_tenant_policy, f"aucune politique de tenant sur app.{table}"
        assert has_tenant_id or table in GLOBAL_TABLES, f"app.{table} sans tenant_id"


def test_app_role_cannot_bypass_rls(admin_url: str) -> None:
    with psycopg.connect(admin_url) as conn:
        row = conn.execute(
            "select rolsuper, rolbypassrls from pg_roles where rolname = 'autorepair_app'"
        ).fetchone()
    assert row == (False, False)


async def test_without_context_nothing_is_visible(
    db: Database, admin_url: str, tenants: tuple[TenantWithOwner, TenantWithOwner]
) -> None:
    async with db._pool.connection() as conn:
        for table in _app_tables(admin_url):
            cur = await conn.execute(f"select count(*) as n from app.{table}")  # noqa: S608
            row = await cur.fetchone()
            assert row is not None
            assert row["n"] == 0, f"app.{table} visible sans contexte"


async def test_tenant_sees_only_its_rows(
    db: Database, admin_url: str, tenants: tuple[TenantWithOwner, TenantWithOwner]
) -> None:
    a, b = tenants
    async with db.tenant(a.tenant.id, a.owner.id) as conn:
        for table in _app_tables(admin_url):
            column = "id" if table == "tenants" else "tenant_id"
            if table == "users":
                continue
            cur = await conn.execute(
                f"select count(*) as n from app.{table} where {column} = %s",  # noqa: S608
                (b.tenant.id,),
            )
            row = await cur.fetchone()
            assert row is not None
            assert row["n"] == 0, f"app.{table} : lignes du tenant B visibles depuis A"

        cur = await conn.execute("select id from app.users")
        visible_users = {row["id"] for row in await cur.fetchall()}
    assert visible_users == {a.owner.id}


async def test_cannot_write_into_another_tenant(
    db: Database, tenants: tuple[TenantWithOwner, TenantWithOwner]
) -> None:
    a, b = tenants
    with pytest.raises(errors.InsufficientPrivilege):
        async with db.tenant(a.tenant.id, a.owner.id) as conn:
            await conn.execute(
                "insert into app.roles (tenant_id, key, name) values (%s, 'intrus', 'Intrus')",
                (b.tenant.id,),
            )

    async with db.tenant(a.tenant.id, a.owner.id) as conn:
        for sql in (
            "update app.tenants set name = 'piraté' where id = %s",
            "update app.roles set name = 'piraté' where tenant_id = %s",
            "delete from app.memberships where tenant_id = %s",
            "delete from app.invitations where tenant_id = %s",
        ):
            cur = await conn.execute(sql, (b.tenant.id,))
            assert cur.rowcount == 0, sql


async def test_cannot_move_a_row_to_another_tenant(
    db: Database, tenants: tuple[TenantWithOwner, TenantWithOwner]
) -> None:
    a, b = tenants
    with pytest.raises(errors.InsufficientPrivilege):
        async with db.tenant(a.tenant.id, a.owner.id) as conn:
            await conn.execute("update app.roles set tenant_id = %s", (b.tenant.id,))


async def test_cannot_assign_a_role_of_another_tenant(
    db: Database, tenants: tuple[TenantWithOwner, TenantWithOwner]
) -> None:
    a, b = tenants
    async with db.tenant(b.tenant.id, b.owner.id) as conn:
        cur = await conn.execute("select id from app.roles where key = 'owner'")
        row = await cur.fetchone()
        assert row is not None
        foreign_role = row["id"]

    intruder = await make_user(db)
    with pytest.raises(errors.ForeignKeyViolation):
        async with db.tenant(a.tenant.id, a.owner.id) as conn:
            await conn.execute(
                "insert into app.memberships (tenant_id, user_id, role_id) values (%s, %s, %s)",
                (a.tenant.id, intruder.id, foreign_role),
            )


async def test_user_context_shows_only_own_memberships(
    db: Database, tenants: tuple[TenantWithOwner, TenantWithOwner]
) -> None:
    a, _ = tenants
    assert [m.tenant.id for m in await service.list_user_tenants(db, a.owner.id)] == [a.tenant.id]
    assert await service.list_user_tenants(db, uuid4()) == []


async def test_context_does_not_leak_between_transactions(
    db: Database, tenants: tuple[TenantWithOwner, TenantWithOwner]
) -> None:
    a, _ = tenants
    single = Database(db._pool.conninfo, min_size=1, max_size=1)
    await single.open()
    try:
        async with single.tenant(a.tenant.id, a.owner.id) as conn:
            await conn.execute("select 1")
        async with single._pool.connection() as conn:
            cur = await conn.execute(
                "select app.current_tenant_id() as t, app.current_user_id() as u"
            )
            row = await cur.fetchone()
        assert row == {"t": None, "u": None}
    finally:
        await single.close()
