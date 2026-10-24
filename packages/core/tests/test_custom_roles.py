"""Rôles personnalisés (F-01) : jamais plus puissants que leur auteur ni que le propriétaire."""

import psycopg
import pytest
from core_factories import make_tenant, make_user

from autorepair_core.db import Database
from autorepair_core.tenancy import audit, service
from autorepair_core.tenancy.errors import (
    BuiltinRoleError,
    RoleEscalationError,
    RoleInUseError,
    RoleKeyTakenError,
)
from autorepair_core.tenancy.permissions import Permission

READ = frozenset({Permission.INCIDENTS_READ, Permission.METRICS_READ})


async def test_custom_role_lifecycle(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id

    role = await service.create_role(db, tid, owner, "astreinte", "Astreinte", READ)
    assert (role.key, role.builtin, role.permissions) == ("astreinte", False, READ)
    with pytest.raises(RoleKeyTakenError):
        await service.create_role(db, tid, owner, "astreinte", "Doublon", READ)

    # Un membre au rôle personnalisé reçoit ses permissions, mises à jour aussitôt.
    member = await make_user(db)
    _, token = await service.create_invitation(db, tid, owner, member.email, "astreinte")
    await service.accept_invitation(db, member.id, token)
    with pytest.raises(RoleInUseError):
        await service.delete_role(db, tid, owner, "astreinte")
    await service.update_role(
        db, tid, owner, "astreinte", permissions=READ | {Permission.FIXES_APPROVE}
    )
    membership = await service.get_membership(db, tid, member.id)
    assert membership is not None and membership.can(Permission.FIXES_APPROVE)

    await service.change_member_role(db, tid, owner, member.id, "reader")
    await service.delete_role(db, tid, owner, "astreinte")
    assert "astreinte" not in {r.key for r in await service.list_roles(db, tid, owner)}
    actions = [e.action for e in await audit.list_events(db, tid, owner)]
    assert {"role.created", "role.updated", "role.deleted"} <= set(actions)


async def test_builtin_roles_are_immutable(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    with pytest.raises(BuiltinRoleError):
        await service.update_role(db, tid, owner, "reader", name="Lecteurs")
    with pytest.raises(BuiltinRoleError):
        await service.delete_role(db, tid, owner, "validator")


async def test_no_escalation_through_custom_roles(db: Database) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    # Même le propriétaire ne crée pas de second propriétaire déguisé.
    with pytest.raises(RoleEscalationError):
        await service.create_role(
            db, tid, owner, "presque_proprio", "Presque", frozenset({Permission.TENANT_DELETE})
        )

    admin = await make_user(db)
    _, token = await service.create_invitation(db, tid, owner, admin.email, "admin")
    await service.accept_invitation(db, admin.id, token)
    validator = await make_user(db)
    _, token = await service.create_invitation(db, tid, owner, validator.email, "validator")
    await service.accept_invitation(db, validator.id, token)

    # Un administrateur compose des rôles dans la limite de ses permissions.
    await service.create_role(
        db, tid, admin.id, "lecture_audit", "Audit", frozenset({Permission.AUDIT_READ})
    )
    # Le validateur, qui n'a pas `audit:read`, ne peut ni créer ni toucher un tel rôle.
    with pytest.raises(RoleEscalationError):
        await service.create_role(
            db, tid, validator.id, "auditeur2", "Audit", frozenset({Permission.AUDIT_READ})
        )
    with pytest.raises(RoleEscalationError):
        await service.update_role(db, tid, validator.id, "lecture_audit", name="Pris")
    with pytest.raises(RoleEscalationError):
        await service.delete_role(db, tid, validator.id, "lecture_audit")


async def test_only_a_live_invitation_keeps_a_role(db: Database, admin_url: str) -> None:
    created = await make_tenant(db)
    tid, owner = created.tenant.id, created.owner.id
    await service.create_role(db, tid, owner, "astreinte", "Astreinte", READ)
    invitation, _ = await service.create_invitation(
        db, tid, owner, "invite@example.com", "astreinte"
    )
    with pytest.raises(RoleInUseError):
        await service.delete_role(db, tid, owner, "astreinte")

    # Une invitation expirée ne s'accepte plus : elle ne retient pas le rôle.
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(
            "update app.invitations set expires_at = now() - interval '1 day' where id = %s",
            (invitation.id,),
        )
    await service.delete_role(db, tid, owner, "astreinte")
    assert "astreinte" not in {r.key for r in await service.list_roles(db, tid, owner)}
