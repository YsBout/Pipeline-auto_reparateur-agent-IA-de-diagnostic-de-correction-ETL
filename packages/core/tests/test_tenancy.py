from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from core_factories import make_tenant, make_user

from autorepair_core.db import Database, fetch_one
from autorepair_core.tenancy import service
from autorepair_core.tenancy.errors import (
    EmailTakenError,
    InvitationInvalidError,
    LastOwnerError,
    RoleEscalationError,
    RoleNotFoundError,
    SelfSuspensionError,
    SlugTakenError,
)
from autorepair_core.tenancy.permissions import BUILTIN_ROLES, Permission


async def test_create_tenant_with_builtin_roles_and_owner(db: Database) -> None:
    created = await make_tenant(db)

    membership = await service.get_membership(db, created.tenant.id, created.owner.id)
    assert membership is not None
    assert membership.role_key == "owner"
    assert membership.permissions == frozenset(Permission)

    roles = await service.list_roles(db, created.tenant.id, created.owner.id)
    assert {r.key for r in roles} == set(BUILTIN_ROLES)
    assert all(r.builtin for r in roles)


async def test_slug_is_unique(db: Database) -> None:
    created = await make_tenant(db)
    with pytest.raises(SlugTakenError):
        await service.create_tenant(db, created.owner.id, "Autre", created.tenant.slug)


async def test_ensure_user_is_idempotent_and_email_unique(db: Database) -> None:
    user = await make_user(db)
    again = await service.ensure_user(db, user.id, user.email.upper(), "Ada")
    assert again.id == user.id
    assert again.email == user.email
    assert again.display_name == "Ada"

    other = await make_user(db)
    with pytest.raises(EmailTakenError):
        await service.ensure_user(db, other.id, user.email)


async def test_non_member_has_no_membership(db: Database) -> None:
    created = await make_tenant(db)
    stranger = await make_user(db)
    assert await service.get_membership(db, created.tenant.id, stranger.id) is None


async def test_invitation_flow(db: Database) -> None:
    created = await make_tenant(db)
    invitee = await make_user(db)

    invitation, token = await service.create_invitation(
        db, created.tenant.id, created.owner.id, invitee.email, "validator"
    )
    assert invitation.role_key == "validator"

    tenant_id = await service.accept_invitation(db, invitee.id, token)
    assert tenant_id == created.tenant.id

    membership = await service.get_membership(db, created.tenant.id, invitee.id)
    assert membership is not None
    assert membership.can(Permission.FIXES_APPROVE)
    assert not membership.can(Permission.CONNECTORS_MANAGE)

    with pytest.raises(InvitationInvalidError):
        await service.accept_invitation(db, invitee.id, token)


async def test_invitation_is_bound_to_its_email(db: Database) -> None:
    created = await make_tenant(db)
    _, token = await service.create_invitation(
        db, created.tenant.id, created.owner.id, "someone@example.com", "reader"
    )
    thief = await make_user(db)
    with pytest.raises(InvitationInvalidError):
        await service.accept_invitation(db, thief.id, token)


async def test_expired_invitation_is_rejected(db: Database, admin_url: str) -> None:
    created = await make_tenant(db)
    invitee = await make_user(db)
    invitation, token = await service.create_invitation(
        db, created.tenant.id, created.owner.id, invitee.email, "reader"
    )
    with psycopg.connect(admin_url) as conn:
        conn.execute(
            "update app.invitations set expires_at = %s where id = %s",
            (datetime.now(UTC) - timedelta(minutes=1), invitation.id),
        )
    with pytest.raises(InvitationInvalidError):
        await service.accept_invitation(db, invitee.id, token)


async def test_unknown_role_is_rejected(db: Database) -> None:
    created = await make_tenant(db)
    with pytest.raises(RoleNotFoundError):
        await service.create_invitation(
            db, created.tenant.id, created.owner.id, "x@example.com", "superuser"
        )


async def test_last_owner_cannot_leave_or_be_demoted(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id

    with pytest.raises(LastOwnerError):
        await service.remove_member(db, tid, owner, owner)
    with pytest.raises(LastOwnerError):
        await service.change_member_role(db, tid, owner, owner, "admin")

    second = await make_user(db)
    _, token = await service.create_invitation(db, tid, owner, second.email, "owner")
    await service.accept_invitation(db, second.id, token)
    await service.change_member_role(db, tid, second.id, owner, "admin")

    members = {m.user.id: m.role_key for m in await service.list_members(db, tid, second.id)}
    assert members == {owner: "admin", second.id: "owner"}


async def test_cannot_grant_a_role_stronger_than_ones_own(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    admin = await make_user(db)
    _, token = await service.create_invitation(db, tid, owner, admin.email, "admin")
    await service.accept_invitation(db, admin.id, token)

    with pytest.raises(RoleEscalationError):
        await service.create_invitation(db, tid, admin.id, "x@example.com", "owner")
    with pytest.raises(RoleEscalationError):
        await service.change_member_role(db, tid, admin.id, admin.id, "owner")

    invitation, _ = await service.create_invitation(db, tid, admin.id, "y@example.com", "validator")
    assert invitation.role_key == "validator"

    # Un administrateur ne rétrograde ni ne retire le propriétaire.
    with pytest.raises(RoleEscalationError):
        await service.change_member_role(db, tid, admin.id, owner, "reader")
    with pytest.raises(RoleEscalationError):
        await service.remove_member(db, tid, admin.id, owner)


async def _join(db: Database, tenant_id, owner_id, role: str):  # type: ignore[no-untyped-def]
    member = await make_user(db)
    _, token = await service.create_invitation(db, tenant_id, owner_id, member.email, role)
    await service.accept_invitation(db, member.id, token)
    return member


async def test_suspended_member_keeps_role_but_loses_access(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    member = await _join(db, tid, owner, "validator")

    await service.set_member_disabled(db, tid, owner, member.id, True)
    assert await service.get_membership(db, tid, member.id) is None
    listed = {m.user.id: m for m in await service.list_members(db, tid, owner)}
    assert listed[member.id].role_key == "validator"
    assert listed[member.id].disabled_at is not None
    # Le membre voit encore le tenant, marqué suspendu, pour comprendre pourquoi il n'entre pas.
    [own] = await service.list_user_tenants(db, member.id)
    assert own.disabled

    await service.set_member_disabled(db, tid, owner, member.id, False)
    membership = await service.get_membership(db, tid, member.id)
    assert membership is not None and membership.role_key == "validator"


async def test_suspension_guards(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    admin = await _join(db, tid, owner, "admin")

    with pytest.raises(SelfSuspensionError):
        await service.set_member_disabled(db, tid, owner, owner, True)
    # Un administrateur ne suspend pas un propriétaire, plus puissant que lui.
    with pytest.raises(RoleEscalationError):
        await service.set_member_disabled(db, tid, admin.id, owner, True)

    # Deux propriétaires : l'un peut suspendre l'autre, mais pas le dernier actif.
    second = await _join(db, tid, owner, "owner")
    await service.set_member_disabled(db, tid, second.id, owner, True)
    with pytest.raises(LastOwnerError):
        await service.remove_member(db, tid, second.id, second.id)


async def test_delete_own_account_leaves_shared_tenants_and_erases_owned_ones(
    db: Database,
) -> None:
    # Tenant A : l'utilisateur en est le seul propriétaire, avec un autre membre -> effacé.
    owned = await make_tenant(db)
    user_id = owned.owner.id
    other = await _join(db, owned.tenant.id, user_id, "admin")
    # Tenant B : simple lecteur -> il en est seulement retiré.
    shared = await make_tenant(db)
    _, token = await service.create_invitation(
        db, shared.tenant.id, shared.owner.id, owned.owner.email, "reader"
    )
    await service.accept_invitation(db, user_id, token)
    # Tenant C : copropriétaire avec un autre propriétaire actif -> conservé.
    co_owned = await make_tenant(db)
    _, token = await service.create_invitation(
        db, co_owned.tenant.id, co_owned.owner.id, owned.owner.email, "owner"
    )
    await service.accept_invitation(db, user_id, token)

    deletion = await service.delete_own_account(db, user_id)

    assert (deletion.tenants_erased, deletion.memberships_removed) == (1, 2)
    assert await service.list_user_tenants(db, other.id) == []
    assert await service.get_membership(db, shared.tenant.id, shared.owner.id) is not None
    assert await service.get_membership(db, co_owned.tenant.id, co_owned.owner.id) is not None
    assert await service.get_membership(db, shared.tenant.id, user_id) is None
    async with db.user(user_id) as conn:
        cur = await conn.execute("select count(*) as n from app.users where id = %s", (user_id,))
        assert (await fetch_one(cur))["n"] == 0
    async with db.tenant(shared.tenant.id, shared.owner.id) as conn:
        cur = await conn.execute(
            "select count(*) as n from app.audit_events where action = 'account.deleted'"
        )
        assert (await fetch_one(cur))["n"] == 1
