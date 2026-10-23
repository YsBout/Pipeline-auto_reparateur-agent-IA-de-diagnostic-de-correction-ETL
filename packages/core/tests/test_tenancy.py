from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from core_factories import make_tenant, make_user

from autorepair_core.db import Database
from autorepair_core.tenancy import service
from autorepair_core.tenancy.errors import (
    EmailTakenError,
    InvitationInvalidError,
    LastOwnerError,
    RoleEscalationError,
    RoleNotFoundError,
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
