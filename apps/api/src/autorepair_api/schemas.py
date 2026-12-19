"""Corps de requête et de réponse de l'API publique."""

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, StringConstraints

from autorepair_core.agent.diagnosis import Diagnosis
from autorepair_core.detection.models import Incident
from autorepair_core.fixes.service import Fix
from autorepair_core.pipelines import AutonomyLevel, GitProvider, Orchestrator
from autorepair_core.tenancy.models import ApiKey, Invitation, TenantMembership, User
from autorepair_core.tenancy.permissions import Permission

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")]
RoleKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,40}$")]


class Assurance(BaseModel):
    """Connexion en cours : niveau d'assurance (aal2 : double authentification) et SSO."""

    aal: str
    sso: bool


class Me(BaseModel):
    user: User
    tenants: list[TenantMembership]
    assurance: Assurance


class TenantCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    slug: Slug


class MemberUpdate(BaseModel):
    role: RoleKey


class MemberStatus(BaseModel):
    """Suspendre (true) ou réactiver (false) un membre."""

    disabled: bool


class AccountDeleted(BaseModel):
    """Bilan de la suppression du compte."""

    tenants_erased: int
    memberships_removed: int
    # Faux si l'identité de connexion n'a pas pu être effacée dans Supabase Auth.
    identity_deleted: bool


class InvitationCreate(BaseModel):
    email: EmailStr
    role: RoleKey


class InvitationCreated(BaseModel):
    invitation: Invitation
    token: str = Field(description="Jeton à transmettre à l'invité. Il n'est affiché qu'une fois.")
    emailed: bool = Field(
        default=False, description="Vrai si l'invitation est partie par e-mail avec son lien."
    )


class InvitationAccept(BaseModel):
    token: Annotated[str, StringConstraints(min_length=20, max_length=200)]


class InvitationAccepted(BaseModel):
    tenant_id: UUID


class AuditChainStatus(BaseModel):
    intact: bool
    first_broken_seq: int | None


class ServiceAccountCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    permissions: frozenset[Permission] = Field(min_length=1)


class ApiKeyCreate(BaseModel):
    expires_in_days: int = Field(ge=1, le=365, description="Durée de validité, 365 jours au plus.")


class ApiKeyCreated(BaseModel):
    api_key: ApiKey
    key: str = Field(
        description="Clé à transmettre à l'intégration. Elle n'est affichée qu'une fois."
    )


class PipelineCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    orchestrator: Orchestrator
    external_id: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ]
    repository: Annotated[str, StringConstraints(max_length=500)] | None = None
    autonomy_level: AutonomyLevel = AutonomyLevel.SUGGESTION


class PipelineUpdate(BaseModel):
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
        | None
    ) = None
    repository: Annotated[str, StringConstraints(max_length=500)] | None = None
    git_provider: GitProvider | None = None
    autonomy_level: AutonomyLevel | None = None
    agent_paused: bool | None = None


class AgentSwitch(BaseModel):
    paused: bool


class IncidentDetail(BaseModel):
    incident: Incident
    diagnosis: Diagnosis | None
    fixes: list[Fix]


class RoleCreate(BaseModel):
    key: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,40}$")]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    permissions: list[Permission] = Field(default_factory=list)


class RoleUpdate(BaseModel):
    name: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
        | None
    ) = None
    permissions: list[Permission] | None = None


class PermissionInfo(BaseModel):
    key: Permission
    owner_only: bool
