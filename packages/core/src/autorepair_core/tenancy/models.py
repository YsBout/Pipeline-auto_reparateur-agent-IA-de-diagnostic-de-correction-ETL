from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel

from autorepair_core.tenancy.permissions import Permission

Plan = Literal["free", "pro", "pilot"]
ActorType = Literal["user", "service_account", "system"]


class User(BaseModel):
    id: UUID
    email: str
    display_name: str | None


class Tenant(BaseModel):
    id: UUID
    name: str
    slug: str
    plan: Plan
    created_at: datetime


class Role(BaseModel):
    id: UUID
    key: str
    name: str
    permissions: frozenset[Permission]
    builtin: bool


class TenantMembership(BaseModel):
    """Tenant vu par l'un de ses membres, avec son rôle."""

    tenant: Tenant
    role_key: str
    permissions: frozenset[Permission]

    def can(self, permission: Permission) -> bool:
        return permission in self.permissions


class Member(BaseModel):
    user: User
    role_key: str
    joined_at: datetime


class Invitation(BaseModel):
    id: UUID
    email: str
    role_key: str
    expires_at: datetime
    accepted_at: datetime | None


class Actor(BaseModel):
    type: ActorType
    id: UUID | None = None


class AuditEvent(BaseModel):
    seq: int
    actor_type: ActorType
    actor_id: UUID | None
    action: str
    object_type: str
    object_id: str | None
    data: dict[str, Any]
    created_at: datetime
    hash: str
