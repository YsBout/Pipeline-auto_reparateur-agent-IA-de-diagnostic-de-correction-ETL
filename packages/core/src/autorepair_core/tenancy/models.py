from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel

from autorepair_core.tenancy.permissions import Permission

ActorType = Literal["user", "service_account", "system"]


class User(BaseModel):
    id: UUID
    email: str
    display_name: str | None


class Tenant(BaseModel):
    id: UUID
    name: str
    slug: str
    agent_paused: bool = False
    # Suppression programmée par le propriétaire (F-38), annulable jusqu'à cette date.
    deletion_scheduled_for: datetime | None = None
    created_at: datetime


class Role(BaseModel):
    id: UUID
    key: str
    name: str
    permissions: frozenset[Permission]
    builtin: bool


class AccountDeletion(BaseModel):
    """Bilan de la suppression d'un compte."""

    tenants_erased: int
    memberships_removed: int


class TenantMembership(BaseModel):
    """Tenant vu par l'un de ses membres, avec son rôle."""

    tenant: Tenant
    role_key: str
    permissions: frozenset[Permission]
    # Exigences de connexion du tenant (F-02) : double authentification, SSO.
    require_mfa: bool = False
    require_sso: bool = False
    # Adhésion suspendue : le membre garde son rôle mais n'accède plus au tenant.
    disabled: bool = False

    def can(self, permission: Permission) -> bool:
        return permission in self.permissions


class Member(BaseModel):
    user: User
    role_key: str
    joined_at: datetime
    disabled_at: datetime | None = None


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


class ServiceAccount(BaseModel):
    id: UUID
    name: str
    permissions: frozenset[Permission]
    created_at: datetime
    disabled_at: datetime | None


class ApiKey(BaseModel):
    id: UUID
    service_account_id: UUID
    prefix: str
    expires_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime


class ServicePrincipal(BaseModel):
    """Appelant authentifié par une clé d'API."""

    tenant_id: UUID
    service_account_id: UUID
    api_key_id: UUID
    permissions: frozenset[Permission]

    def can(self, permission: Permission) -> bool:
        return permission in self.permissions

    @property
    def actor(self) -> Actor:
        return Actor(type="service_account", id=self.service_account_id)
