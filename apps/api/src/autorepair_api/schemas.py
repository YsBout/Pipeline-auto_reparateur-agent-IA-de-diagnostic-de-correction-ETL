"""Corps de requête et de réponse de l'API publique."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, StringConstraints

from autorepair_core.tenancy.models import Invitation, TenantMembership, User

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")]
RoleKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,40}$")]


class Me(BaseModel):
    user: User
    tenants: list[TenantMembership]


class TenantCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    slug: Slug


class MemberUpdate(BaseModel):
    role: RoleKey


class InvitationCreate(BaseModel):
    email: EmailStr
    role: RoleKey


class InvitationCreated(BaseModel):
    invitation: Invitation
    token: str = Field(description="Jeton à transmettre à l'invité. Il n'est affiché qu'une fois.")


class InvitationAccept(BaseModel):
    token: Annotated[str, StringConstraints(min_length=20, max_length=200)]


class InvitationAccepted(BaseModel):
    tenant_id: UUID


class AuditChainStatus(BaseModel):
    intact: bool
    first_broken_seq: int | None
