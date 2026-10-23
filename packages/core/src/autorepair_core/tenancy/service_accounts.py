"""Comptes de service et clés d'API (F-35)."""

import hashlib
import re
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from psycopg import errors

from autorepair_core.db import Connection, Database, fetch_one
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.errors import (
    NameTakenError,
    RoleEscalationError,
    ServiceAccountNotFoundError,
)
from autorepair_core.tenancy.models import (
    Actor,
    ApiKey,
    ServiceAccount,
    ServicePrincipal,
)
from autorepair_core.tenancy.permissions import Permission

KEY_PREFIX = "ark"
MAX_KEY_TTL = timedelta(days=365)
_KEY_PATTERN = re.compile(rf"^{KEY_PREFIX}_([0-9a-f]{{12}})_([A-Za-z0-9_-]{{20,}})$")

_KEY_COLUMNS = "id, service_account_id, prefix, expires_at, revoked_at, last_used_at, created_at"


def _hash(secret: str) -> bytes:
    return hashlib.sha256(secret.encode()).digest()


def looks_like_api_key(token: str) -> bool:
    return token.startswith(f"{KEY_PREFIX}_")


async def create_service_account(
    db: Database,
    tenant_id: UUID,
    actor_id: UUID,
    name: str,
    permissions: frozenset[Permission],
) -> ServiceAccount:
    try:
        async with db.tenant(tenant_id, actor_id) as conn:
            await _guard_permissions(conn, permissions)
            cur = await conn.execute(
                """
                insert into app.service_accounts (tenant_id, name, permissions, created_by)
                values (app.current_tenant_id(), %s, %s, %s)
                returning id, name, permissions, created_at, disabled_at
                """,
                (name, sorted(permissions), actor_id),
            )
            row = await fetch_one(cur)
            await audit.record(
                conn,
                Actor(type="user", id=actor_id),
                "service_account.created",
                "service_account",
                row["id"],
                {"name": name, "permissions": sorted(permissions)},
            )
    except errors.UniqueViolation as exc:
        if exc.diag.constraint_name == "service_accounts_tenant_id_name_key":
            raise NameTakenError(name) from exc
        raise
    return ServiceAccount.model_validate(row)


async def list_service_accounts(
    db: Database, tenant_id: UUID, user_id: UUID
) -> list[ServiceAccount]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select id, name, permissions, created_at, disabled_at "
            "from app.service_accounts order by name"
        )
        return [ServiceAccount.model_validate(row) for row in await cur.fetchall()]


async def disable_service_account(
    db: Database, tenant_id: UUID, actor_id: UUID, service_account_id: UUID
) -> None:
    """Désactive le compte : toutes ses clés cessent immédiatement de fonctionner."""
    async with db.tenant(tenant_id, actor_id) as conn:
        cur = await conn.execute(
            "update app.service_accounts set disabled_at = coalesce(disabled_at, now()) "
            "where id = %s",
            (service_account_id,),
        )
        if cur.rowcount == 0:
            raise ServiceAccountNotFoundError(service_account_id)
        await conn.execute(
            "update app.api_keys set revoked_at = coalesce(revoked_at, now()) "
            "where service_account_id = %s",
            (service_account_id,),
        )
        await audit.record(
            conn,
            Actor(type="user", id=actor_id),
            "service_account.disabled",
            "service_account",
            service_account_id,
        )


async def create_api_key(
    db: Database,
    tenant_id: UUID,
    actor_id: UUID,
    service_account_id: UUID,
    ttl: timedelta,
) -> tuple[ApiKey, str]:
    """Émet une clé. Sa valeur n'est renvoyée qu'ici : seule son empreinte est stockée."""
    if not timedelta(0) < ttl <= MAX_KEY_TTL:
        raise ValueError("durée de validité hors limites")
    prefix, secret = secrets.token_hex(6), secrets.token_urlsafe(32)
    async with db.tenant(tenant_id, actor_id) as conn:
        cur = await conn.execute(
            "select 1 from app.service_accounts where id = %s and disabled_at is null",
            (service_account_id,),
        )
        if await cur.fetchone() is None:
            raise ServiceAccountNotFoundError(service_account_id)
        cur = await conn.execute(
            f"""
            insert into app.api_keys
              (tenant_id, service_account_id, prefix, secret_hash, expires_at, created_by)
            values (app.current_tenant_id(), %s, %s, %s, %s, %s)
            returning {_KEY_COLUMNS}
            """,  # noqa: S608 (liste de colonnes constante)
            (service_account_id, prefix, _hash(secret), datetime.now(UTC) + ttl, actor_id),
        )
        row = await fetch_one(cur)
        await audit.record(
            conn,
            Actor(type="user", id=actor_id),
            "api_key.created",
            "api_key",
            row["id"],
            {"service_account_id": str(service_account_id), "prefix": prefix},
        )
    return ApiKey.model_validate(row), f"{KEY_PREFIX}_{prefix}_{secret}"


async def list_api_keys(
    db: Database, tenant_id: UUID, user_id: UUID, service_account_id: UUID
) -> list[ApiKey]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            f"select {_KEY_COLUMNS} from app.api_keys "  # noqa: S608 (colonnes constantes)
            "where service_account_id = %s order by created_at",
            (service_account_id,),
        )
        return [ApiKey.model_validate(row) for row in await cur.fetchall()]


async def revoke_api_key(db: Database, tenant_id: UUID, actor_id: UUID, key_id: UUID) -> bool:
    async with db.tenant(tenant_id, actor_id) as conn:
        cur = await conn.execute(
            "update app.api_keys set revoked_at = now() where id = %s and revoked_at is null",
            (key_id,),
        )
        if cur.rowcount:
            await audit.record(
                conn, Actor(type="user", id=actor_id), "api_key.revoked", "api_key", key_id
            )
        return cur.rowcount > 0


async def authenticate(db: Database, raw_key: str) -> ServicePrincipal | None:
    match = _KEY_PATTERN.match(raw_key)
    if match is None:
        return None
    prefix, secret = match.groups()
    async with db.anonymous() as conn:
        cur = await conn.execute(
            "select * from app.authenticate_api_key(%s, %s)", (prefix, _hash(secret))
        )
        row = await cur.fetchone()
    if row is None:
        return None
    return ServicePrincipal(
        tenant_id=row["tenant_id"],
        service_account_id=row["service_account_id"],
        api_key_id=row["api_key_id"],
        permissions=frozenset(row["permissions"]),
    )


async def _guard_permissions(conn: Connection, permissions: frozenset[Permission]) -> None:
    """Un compte de service ne reçoit pas plus de droits que son créateur."""
    cur = await conn.execute(
        """
        select %s::text[] <@ coalesce(r.permissions, '{}') as allowed
        from app.memberships m join app.roles r on r.id = m.role_id
        where m.user_id = app.current_user_id()
        """,
        (sorted(permissions),),
    )
    row = await cur.fetchone()
    if row is None or not row["allowed"]:
        raise RoleEscalationError("permissions du compte de service")
