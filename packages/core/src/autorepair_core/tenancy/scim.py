"""Provisionnement SCIM 2.0 des membres (F-02, RFC 7643 et 7644, ressource User).

L'annuaire de l'entreprise appelle l'API SCIM du tenant avec un jeton qui lui est propre.
Chaque utilisateur provisionné, actif, devient membre avec le rôle choisi dès qu'il a un
compte (à sa première connexion, s'il n'en a pas encore) ; désactivé ou supprimé, il perd son
adhésion. Un propriétaire n'est jamais retiré par l'annuaire.
"""

import secrets
from datetime import datetime
from uuid import UUID

from psycopg import errors
from pydantic import BaseModel

from autorepair_core.db import Connection, Database, fetch_one
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor
from autorepair_core.tenancy.service import _grantable_role_id, hash_token

DIRECTORY = Actor(type="system")
TOKEN_PREFIX = "scim_"  # noqa: S105 (préfixe des jetons, pas un secret)


class ScimError(Exception):
    pass


class ScimConflictError(ScimError):
    pass


class ScimConfig(BaseModel):
    role_key: str
    created_at: datetime


class ScimEnabled(BaseModel):
    config: ScimConfig
    # Jeton à saisir dans l'annuaire ; affiché une seule fois.
    token: str


class ScimUser(BaseModel):
    id: UUID
    user_name: str
    external_id: str | None
    display_name: str | None
    active: bool
    user_id: UUID | None
    created_at: datetime
    updated_at: datetime


async def enable(db: Database, tenant_id: UUID, actor: Actor, role_key: str) -> ScimEnabled:
    """Émet un nouveau jeton SCIM (l'ancien cesse de fonctionner) et fixe le rôle donné."""
    if role_key == "owner":
        raise ScimError("l'annuaire ne peut pas nommer de propriétaire")
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    async with db.tenant(tenant_id, actor.id) as conn:
        role_id = await _grantable_role_id(conn, role_key)
        cur = await conn.execute(
            """
            insert into app.scim_configs (tenant_id, token_hash, role_id, created_by)
            values (app.current_tenant_id(), %s, %s, %s)
            on conflict (tenant_id) do update
              set token_hash = excluded.token_hash, role_id = excluded.role_id,
                  created_by = excluded.created_by, created_at = now()
            returning created_at
            """,
            (hash_token(token), role_id, actor.id),
        )
        created_at = (await fetch_one(cur))["created_at"]
        await audit.record(conn, actor, "scim.enabled", "tenant", tenant_id, {"role": role_key})
    return ScimEnabled(config=ScimConfig(role_key=role_key, created_at=created_at), token=token)


async def get_config(db: Database, tenant_id: UUID, user_id: UUID) -> ScimConfig | None:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select r.key as role_key, c.created_at from app.scim_configs c "
            "join app.roles r on r.id = c.role_id"
        )
        row = await cur.fetchone()
    return None if row is None else ScimConfig.model_validate(row)


async def disable(db: Database, tenant_id: UUID, actor: Actor) -> bool:
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute("delete from app.scim_configs")
        if cur.rowcount == 0:
            return False
        await audit.record(conn, actor, "scim.disabled", "tenant", tenant_id)
    return True


async def tenant_for_token(db: Database, token: str | None) -> UUID | None:
    if not token or not token.startswith(TOKEN_PREFIX) or len(token) > 200:
        return None
    async with db.anonymous() as conn:
        cur = await conn.execute(
            "select app.scim_tenant_for_token(%s) as tenant_id", (hash_token(token),)
        )
        row = await cur.fetchone()
    return None if row is None else row["tenant_id"]


async def claim_memberships(db: Database, user_id: UUID) -> int:
    """À la connexion : adhésions des tenants qui ont provisionné cet utilisateur."""
    async with db.user(user_id) as conn:
        cur = await conn.execute("select app.claim_scim_memberships() as count")
        return int((await fetch_one(cur))["count"])


async def _sync(conn: Connection, user: ScimUser, action: str) -> ScimUser:
    await conn.execute("select app.sync_scim_user(%s)", (user.id,))
    await audit.record(
        conn, DIRECTORY, action, "user", user.user_id or user.id,
        {"user_name": user.user_name, "active": user.active},
    )  # fmt: skip
    cur = await conn.execute(
        "select * from app.scim_users where id = %s",
        (user.id,),
    )
    return ScimUser.model_validate(await fetch_one(cur))


async def list_users(
    db: Database, tenant_id: UUID, user_name: str | None, start: int, count: int
) -> tuple[int, list[ScimUser]]:
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "select count(*) as total from app.scim_users "
            "where %(name)s::text is null or user_name = lower(%(name)s)",
            {"name": user_name},
        )
        total = int((await fetch_one(cur))["total"])
        cur = await conn.execute(
            "select * from app.scim_users "
            "where %(name)s::text is null or user_name = lower(%(name)s) "
            "order by created_at, id offset %(offset)s limit %(limit)s",
            {"name": user_name, "offset": max(start - 1, 0), "limit": count},
        )
        return total, [ScimUser.model_validate(r) for r in await cur.fetchall()]


async def get_user(db: Database, tenant_id: UUID, scim_id: UUID) -> ScimUser | None:
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "select * from app.scim_users where id = %s",
            (scim_id,),
        )
        row = await cur.fetchone()
    return None if row is None else ScimUser.model_validate(row)


async def create_user(
    db: Database,
    tenant_id: UUID,
    *,
    user_name: str,
    external_id: str | None,
    display_name: str | None,
    active: bool,
) -> ScimUser:
    try:
        async with db.tenant(tenant_id) as conn:
            cur = await conn.execute(
                """
                insert into app.scim_users
                  (tenant_id, user_name, external_id, display_name, active)
                values (app.current_tenant_id(), lower(%s), %s, %s, %s)
                returning *
                """,
                (user_name, external_id, display_name, active),
            )
            user = ScimUser.model_validate(await fetch_one(cur))
            return await _sync(conn, user, "scim.user_provisioned")
    except errors.UniqueViolation as exc:
        raise ScimConflictError(user_name) from exc
    except errors.CheckViolation as exc:
        raise ScimError("userName doit être une adresse e-mail") from exc


async def update_user(
    db: Database,
    tenant_id: UUID,
    scim_id: UUID,
    *,
    user_name: str | None = None,
    external_id: str | None = None,
    display_name: str | None = None,
    active: bool | None = None,
) -> ScimUser | None:
    """Mise à jour partielle (PATCH) ou complète (PUT) ; un changement d'adresse retire
    l'adhésion de l'ancien compte avant de rattacher le nouveau."""
    try:
        async with db.tenant(tenant_id) as conn:
            cur = await conn.execute(
                "select * from app.scim_users where id = %s for update",
                (scim_id,),
            )
            row = await cur.fetchone()
            if row is None:
                return None
            before = ScimUser.model_validate(row)
            moved = user_name is not None and user_name.lower() != before.user_name
            if moved and before.active:
                await conn.execute(
                    "update app.scim_users set active = false where id = %s", (scim_id,)
                )
                await conn.execute("select app.sync_scim_user(%s)", (scim_id,))
            cur = await conn.execute(
                """
                update app.scim_users set
                  user_name = coalesce(lower(%(user_name)s), user_name),
                  external_id = coalesce(%(external_id)s, external_id),
                  display_name = coalesce(%(display_name)s, display_name),
                  active = coalesce(%(active)s, %(was_active)s),
                  user_id = case when %(moved)s then null else user_id end,
                  updated_at = now()
                where id = %(id)s
                returning *
                """,
                {
                    "id": scim_id,
                    "user_name": user_name,
                    "external_id": external_id,
                    "display_name": display_name,
                    "active": active,
                    "was_active": before.active,
                    "moved": moved,
                },
            )
            after = ScimUser.model_validate(await fetch_one(cur))
            action = "scim.user_updated" if after.active else "scim.user_deactivated"
            return await _sync(conn, after, action)
    except errors.UniqueViolation as exc:
        raise ScimConflictError(user_name or "") from exc


async def delete_user(db: Database, tenant_id: UUID, scim_id: UUID) -> bool:
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "update app.scim_users set active = false where id = %s returning *",
            (scim_id,),
        )
        row = await cur.fetchone()
        if row is None:
            return False
        await _sync(conn, ScimUser.model_validate(row), "scim.user_deleted")
        await conn.execute("delete from app.scim_users where id = %s", (scim_id,))
    return True
