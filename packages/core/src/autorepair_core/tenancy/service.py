"""Opérations sur les comptes et les tenants (F-01). Toutes passent par la RLS."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from psycopg import errors
from psycopg.rows import DictRow

from autorepair_core.db import Connection, Database, fetch_one, set_context
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.errors import (
    BuiltinRoleError,
    EmailTakenError,
    InvitationInvalidError,
    LastOwnerError,
    RoleEscalationError,
    RoleInUseError,
    RoleKeyTakenError,
    RoleNotFoundError,
    SelfSuspensionError,
    SlugTakenError,
)
from autorepair_core.tenancy.models import (
    AccountDeletion,
    Actor,
    Invitation,
    Member,
    Role,
    Tenant,
    TenantMembership,
    User,
)
from autorepair_core.tenancy.permissions import BUILTIN_ROLES, OWNER_ONLY, OWNER_ROLE, Permission

INVITATION_TTL = timedelta(days=7)


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def ensure_user(
    db: Database, user_id: UUID, email: str, display_name: str | None = None
) -> User:
    """Crée ou met à jour l'utilisateur à partir de son identité Supabase Auth."""
    try:
        async with db.user(user_id) as conn:
            cur = await conn.execute(
                """
                insert into app.users (id, email, display_name) values (%s, %s, %s)
                on conflict (id) do update
                  set email = excluded.email,
                      display_name = coalesce(excluded.display_name, app.users.display_name)
                returning id, email, display_name
                """,
                (user_id, email.lower(), display_name),
            )
            row = await fetch_one(cur)
    except errors.UniqueViolation as exc:
        if exc.diag.constraint_name == "users_email_key":
            raise EmailTakenError(email) from exc
        raise
    return User.model_validate(row)


async def create_tenant(db: Database, owner_id: UUID, name: str, slug: str) -> Tenant:
    """Crée le tenant, ses rôles intégrés et l'adhésion du propriétaire, en une transaction."""
    tenant_id = uuid4()
    try:
        async with db.tenant(tenant_id, owner_id) as conn:
            cur = await conn.execute(
                "insert into app.tenants as t (id, name, slug) values (%s, %s, %s) "
                "returning t.id, t.name, t.slug, t.agent_paused, t.deletion_scheduled_for, "
                "t.created_at",
                (tenant_id, name, slug),
            )
            row = await fetch_one(cur)
            async with conn.cursor() as roles_cur:
                await roles_cur.executemany(
                    "insert into app.roles (tenant_id, key, name, permissions, builtin) "
                    "values (%s, %s, %s, %s, true)",
                    [
                        (tenant_id, key, label, sorted(perms))
                        for key, (label, perms) in BUILTIN_ROLES.items()
                    ],
                )
            await conn.execute(
                "insert into app.memberships (tenant_id, user_id, role_id) "
                "select %s, %s, id from app.roles where key = %s",
                (tenant_id, owner_id, OWNER_ROLE),
            )
            await audit.record(
                conn,
                Actor(type="user", id=owner_id),
                "tenant.created",
                "tenant",
                tenant_id,
                {"slug": slug},
            )
    except errors.UniqueViolation as exc:
        if exc.diag.constraint_name == "tenants_slug_key":
            raise SlugTakenError(slug) from exc
        raise
    return Tenant.model_validate(row)


async def list_user_tenants(db: Database, user_id: UUID) -> list[TenantMembership]:
    async with db.user(user_id) as conn:
        cur = await conn.execute(
            """
            select t.id, t.name, t.slug, t.agent_paused, t.deletion_scheduled_for, t.created_at,
                   r.key as role_key, r.permissions, sec.require_mfa, sec.require_sso,
                   m.disabled_at is not null as disabled
            from app.memberships m
            join app.tenants t on t.id = m.tenant_id
            join app.roles r on r.id = m.role_id
            join app.my_tenant_security() sec on sec.tenant_id = m.tenant_id
            where m.user_id = app.current_user_id()
            order by t.name
            """
        )
        return [_membership(row) for row in await cur.fetchall()]


async def get_membership(db: Database, tenant_id: UUID, user_id: UUID) -> TenantMembership | None:
    """Rôle de l'utilisateur dans le tenant, ou None s'il n'en est pas membre ou si son adhésion
    est suspendue : un membre suspendu n'ouvre plus rien."""
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            """
            select t.id, t.name, t.slug, t.agent_paused, t.deletion_scheduled_for, t.created_at,
                   r.key as role_key, r.permissions, sec.require_mfa, sec.require_sso
            from app.memberships m
            join app.tenants t on t.id = m.tenant_id
            join app.roles r on r.id = m.role_id
            join app.my_tenant_security() sec on sec.tenant_id = m.tenant_id
            where m.user_id = app.current_user_id() and m.disabled_at is null
            """
        )
        row = await cur.fetchone()
    return None if row is None else _membership(row)


async def list_roles(db: Database, tenant_id: UUID, user_id: UUID) -> list[Role]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select id, key, name, permissions, builtin from app.roles order by builtin desc, key"
        )
        return [Role.model_validate(row) for row in await cur.fetchall()]


# Rôles personnalisés (F-01) ----------------------------------------------------------------


async def _own_permissions(conn: Connection) -> frozenset[Permission]:
    cur = await conn.execute(
        "select r.permissions from app.memberships m join app.roles r on r.id = m.role_id "
        "where m.user_id = app.current_user_id()"
    )
    row = await cur.fetchone()
    return frozenset(Permission(p) for p in (row["permissions"] if row else []))


def _check_grantable(permissions: frozenset[Permission], own: frozenset[Permission]) -> None:
    """Un rôle personnalisé ne donne jamais plus que les permissions de son auteur, ni celles du
    seul propriétaire (supprimer le tenant, exporter ses données)."""
    if permissions & OWNER_ONLY:
        raise RoleEscalationError("permission réservée au propriétaire")
    if not permissions <= own:
        raise RoleEscalationError("permissions supérieures aux siennes")


async def create_role(
    db: Database,
    tenant_id: UUID,
    actor_id: UUID,
    key: str,
    name: str,
    permissions: frozenset[Permission],
) -> Role:
    async with db.tenant(tenant_id, actor_id) as conn:
        _check_grantable(permissions, await _own_permissions(conn))
        try:
            cur = await conn.execute(
                """
                insert into app.roles (tenant_id, key, name, permissions)
                values (app.current_tenant_id(), %s, %s, %s)
                returning id, key, name, permissions, builtin
                """,
                (key, name, sorted(permissions)),
            )
        except errors.UniqueViolation as exc:
            raise RoleKeyTakenError(key) from exc
        role = Role.model_validate(await fetch_one(cur))
        await audit.record(
            conn,
            Actor(type="user", id=actor_id),
            "role.created",
            "role",
            role.id,
            {"key": key, "permissions": sorted(permissions)},
        )
    return role


async def update_role(
    db: Database,
    tenant_id: UUID,
    actor_id: UUID,
    key: str,
    *,
    name: str | None = None,
    permissions: frozenset[Permission] | None = None,
) -> Role:
    """Modifie un rôle personnalisé ; ses membres reçoivent aussitôt les nouvelles permissions."""
    async with db.tenant(tenant_id, actor_id) as conn:
        cur = await conn.execute(
            "select id, permissions, builtin from app.roles where key = %s for update", (key,)
        )
        current = await cur.fetchone()
        if current is None:
            raise RoleNotFoundError(key)
        if current["builtin"]:
            raise BuiltinRoleError(key)
        own = await _own_permissions(conn)
        # On ne touche pas un rôle plus puissant que le sien, même pour le restreindre.
        if not frozenset(Permission(p) for p in current["permissions"]) <= own:
            raise RoleEscalationError(key)
        if permissions is not None:
            _check_grantable(permissions, own)
        cur = await conn.execute(
            """
            update app.roles set name = coalesce(%s, name), permissions = coalesce(%s, permissions)
            where id = %s
            returning id, key, name, permissions, builtin
            """,
            (name, sorted(permissions) if permissions is not None else None, current["id"]),
        )
        role = Role.model_validate(await fetch_one(cur))
        await audit.record(
            conn,
            Actor(type="user", id=actor_id),
            "role.updated",
            "role",
            role.id,
            {"key": key, "name": name, "permissions": sorted(role.permissions)},
        )
    return role


async def delete_role(db: Database, tenant_id: UUID, actor_id: UUID, key: str) -> None:
    async with db.tenant(tenant_id, actor_id) as conn:
        cur = await conn.execute(
            """
            select r.id, r.builtin, r.permissions,
                   exists (select 1 from app.memberships m where m.role_id = r.id)
                   or exists (select 1 from app.invitations i
                              where i.role_id = r.id and i.accepted_at is null
                                and i.expires_at > now()) as used
            from app.roles r where r.key = %s
            """,
            (key,),
        )
        role = await cur.fetchone()
        if role is None:
            raise RoleNotFoundError(key)
        if role["builtin"]:
            raise BuiltinRoleError(key)
        if not frozenset(Permission(p) for p in role["permissions"]) <= await _own_permissions(
            conn
        ):
            raise RoleEscalationError(key)
        if role["used"]:
            raise RoleInUseError(key)
        # Invitations acceptées ou expirées : elles référencent le rôle, on les retire avec lui.
        # Le journal d'audit en garde la trace.
        await conn.execute("delete from app.invitations where role_id = %s", (role["id"],))
        await conn.execute("delete from app.roles where id = %s", (role["id"],))
        await audit.record(
            conn, Actor(type="user", id=actor_id), "role.deleted", "role", role["id"], {"key": key}
        )


async def list_members(db: Database, tenant_id: UUID, user_id: UUID) -> list[Member]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            """
            select u.id, u.email, u.display_name, r.key as role_key, m.created_at, m.disabled_at
            from app.memberships m
            join app.users u on u.id = m.user_id
            join app.roles r on r.id = m.role_id
            order by u.email
            """
        )
        return [
            Member(
                user=User.model_validate(row),
                role_key=row["role_key"],
                joined_at=row["created_at"],
                disabled_at=row["disabled_at"],
            )
            for row in await cur.fetchall()
        ]


async def change_member_role(
    db: Database, tenant_id: UUID, actor_id: UUID, member_id: UUID, role_key: str
) -> None:
    async with db.tenant(tenant_id, actor_id) as conn:
        role_id = await _grantable_role_id(conn, role_key)
        await _guard_target(conn, member_id)
        await _guard_last_owner(conn, member_id, losing_owner=role_key != OWNER_ROLE)
        cur = await conn.execute(
            "update app.memberships set role_id = %s where user_id = %s", (role_id, member_id)
        )
        if cur.rowcount == 0:
            raise RoleNotFoundError("membre introuvable")
        await audit.record(
            conn,
            Actor(type="user", id=actor_id),
            "membership.role_changed",
            "user",
            member_id,
            {"role": role_key},
        )


async def remove_member(db: Database, tenant_id: UUID, actor_id: UUID, member_id: UUID) -> bool:
    async with db.tenant(tenant_id, actor_id) as conn:
        await _guard_target(conn, member_id)
        await _guard_last_owner(conn, member_id, losing_owner=True)
        cur = await conn.execute("delete from app.memberships where user_id = %s", (member_id,))
        if cur.rowcount:
            await audit.record(
                conn, Actor(type="user", id=actor_id), "membership.removed", "user", member_id
            )
        return cur.rowcount > 0


async def set_member_disabled(
    db: Database, tenant_id: UUID, actor_id: UUID, member_id: UUID, disabled: bool
) -> None:
    """Suspend ou réactive un membre. On ne suspend ni soi-même (Sécurité du compte), ni un
    membre plus puissant que soi, ni le dernier propriétaire actif."""
    if member_id == actor_id:
        raise SelfSuspensionError
    async with db.tenant(tenant_id, actor_id) as conn:
        await _guard_target(conn, member_id)
        await _guard_last_owner(conn, member_id, losing_owner=disabled)
        cur = await conn.execute(
            """
            update app.memberships
               set disabled_at = case when %(disabled)s then coalesce(disabled_at, now()) end,
                   disabled_by = case when %(disabled)s then %(actor)s::uuid end
             where user_id = %(member)s
            """,
            {"disabled": disabled, "actor": actor_id, "member": member_id},
        )
        if cur.rowcount == 0:
            raise RoleNotFoundError("membre introuvable")
        await audit.record(
            conn,
            Actor(type="user", id=actor_id),
            "membership.disabled" if disabled else "membership.enabled",
            "user",
            member_id,
        )


async def delete_own_account(db: Database, user_id: UUID) -> AccountDeletion:
    """L'utilisateur supprime définitivement son compte. Les tenants dont il est le seul
    propriétaire (aucun autre propriétaire actif) sont effacés avec toutes leurs données, même
    s'ils comptent d'autres membres ; dans les autres, il est seulement retiré. Son profil est
    enfin supprimé. L'identité de connexion (Supabase Auth) est effacée par l'appelant."""
    actor = Actor(type="user", id=user_id)
    async with db.user(user_id) as conn:
        cur = await conn.execute(
            "select tenant_id from app.memberships where user_id = app.current_user_id()"
        )
        tenant_ids: list[UUID] = [row["tenant_id"] for row in await cur.fetchall()]
    erased: list[UUID] = []
    for tenant_id in tenant_ids:
        async with db.tenant(tenant_id, user_id) as conn:
            cur = await conn.execute(
                """
                select bool_or(m.user_id = %(user)s and r.key = %(owner)s) as is_owner,
                       count(*) filter (
                         where m.user_id <> %(user)s and r.key = %(owner)s
                           and m.disabled_at is null
                       ) as other_owners
                from app.memberships m join app.roles r on r.id = m.role_id
                """,
                {"user": user_id, "owner": OWNER_ROLE},
            )
            row = await fetch_one(cur)
            if row["is_owner"] and row["other_owners"] == 0:
                # Effacement immédiat : même fonction que la suppression programmée d'un
                # tenant, avec une échéance fixée à maintenant.
                await conn.execute(
                    "update app.tenants set deletion_requested_at = now(), "
                    "deletion_scheduled_for = now(), agent_paused = true where id = %s",
                    (tenant_id,),
                )
                await audit.record(conn, actor, "account.deleted", "user", user_id)
                await conn.execute("select app.erase_tenant(%s)", (tenant_id,))
                erased.append(tenant_id)
            else:
                await audit.record(conn, actor, "account.deleted", "user", user_id)
                await conn.execute("delete from app.memberships where user_id = %s", (user_id,))
    async with db.user(user_id) as conn:
        await conn.execute("delete from app.users where id = app.current_user_id()")
    return AccountDeletion(
        tenants_erased=len(erased), memberships_removed=len(tenant_ids) - len(erased)
    )


async def create_invitation(
    db: Database, tenant_id: UUID, inviter_id: UUID, email: str, role_key: str
) -> tuple[Invitation, str]:
    """Crée une invitation. Le jeton n'est renvoyé qu'ici : seule son empreinte est stockée."""
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + INVITATION_TTL
    async with db.tenant(tenant_id, inviter_id) as conn:
        role_id = await _grantable_role_id(conn, role_key)
        cur = await conn.execute(
            """
            insert into app.invitations
              (tenant_id, email, role_id, token_hash, invited_by, expires_at)
            values (app.current_tenant_id(), %s, %s, %s, %s, %s)
            returning id, email, expires_at, accepted_at
            """,
            (email.lower(), role_id, hash_token(token), inviter_id, expires_at),
        )
        row = await fetch_one(cur)
        await audit.record(
            conn,
            Actor(type="user", id=inviter_id),
            "invitation.created",
            "invitation",
            row["id"],
            {"email": row["email"], "role": role_key},
        )
    return Invitation(role_key=role_key, **row), token


async def accept_invitation(db: Database, user_id: UUID, token: str) -> UUID:
    """Rattache l'utilisateur au tenant de l'invitation et renvoie l'identifiant du tenant."""
    try:
        async with db.user(user_id) as conn:
            cur = await conn.execute(
                "select app.accept_invitation(%s) as tenant_id", (hash_token(token),)
            )
            row = await fetch_one(cur)
            tenant_id: UUID = row["tenant_id"]
            await set_context(conn, tenant_id=tenant_id, user_id=user_id)
            await audit.record(
                conn,
                Actor(type="user", id=user_id),
                "membership.created",
                "user",
                user_id,
                {"via": "invitation"},
            )
    except errors.NoDataFound as exc:
        raise InvitationInvalidError from exc
    return tenant_id


async def _grantable_role_id(conn: Connection, role_key: str) -> UUID:
    """Rôle attribuable par l'utilisateur courant, dont les permissions couvrent celles du rôle."""
    cur = await conn.execute(
        """
        select r.id, r.permissions <@ coalesce(own.permissions, '{}') as grantable
        from app.roles r
        left join lateral (
          select ro.permissions
          from app.memberships m join app.roles ro on ro.id = m.role_id
          where m.user_id = app.current_user_id()
        ) own on true
        where r.key = %s
        """,
        (role_key,),
    )
    row = await cur.fetchone()
    if row is None:
        raise RoleNotFoundError(role_key)
    if not row["grantable"]:
        raise RoleEscalationError(role_key)
    role_id: UUID = row["id"]
    return role_id


async def _guard_target(conn: Connection, member_id: UUID) -> None:
    """On ne modifie ni ne retire un membre plus puissant que soi."""
    cur = await conn.execute(
        """
        select target.permissions <@ coalesce(own.permissions, '{}') as allowed
        from app.memberships m join app.roles target on target.id = m.role_id
        left join lateral (
          select ro.permissions
          from app.memberships om join app.roles ro on ro.id = om.role_id
          where om.user_id = app.current_user_id()
        ) own on true
        where m.user_id = %s
        """,
        (member_id,),
    )
    row = await cur.fetchone()
    if row is not None and not row["allowed"]:
        raise RoleEscalationError("membre plus puissant")


async def _guard_last_owner(conn: Connection, member_id: UUID, *, losing_owner: bool) -> None:
    """Un tenant garde toujours au moins un propriétaire actif (non suspendu)."""
    if not losing_owner:
        return
    cur = await conn.execute(
        """
        select count(*) filter (where r.key = %(owner)s and m.disabled_at is null) as owners,
               bool_or(m.user_id = %(member)s and r.key = %(owner)s and m.disabled_at is null)
                 as member_is_owner
        from app.memberships m join app.roles r on r.id = m.role_id
        """,
        {"owner": OWNER_ROLE, "member": member_id},
    )
    row = await cur.fetchone()
    if row and row["member_is_owner"] and row["owners"] <= 1:
        raise LastOwnerError


def _membership(row: DictRow) -> TenantMembership:
    return TenantMembership(
        tenant=Tenant.model_validate(row),
        role_key=str(row["role_key"]),
        permissions=frozenset(row["permissions"]),
        require_mfa=bool(row.get("require_mfa")),
        require_sso=bool(row.get("require_sso")),
        disabled=bool(row.get("disabled")),
    )
