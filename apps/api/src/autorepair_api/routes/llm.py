"""Configuration du LLM par le client (chapitre 5) : profils, vérification, affectation, usage."""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from autorepair_api.deps import DbDep, IdentityDep, RecentIdentityDep, require
from autorepair_core.config import Environment
from autorepair_core.llm import profiles
from autorepair_core.llm.gateway import LLMClient
from autorepair_core.llm.profiles import Profile, ProfileSettings, Task
from autorepair_core.llm.verification import verify_profile
from autorepair_core.secrets import SecretStore
from autorepair_core.tenancy.models import Actor, TenantMembership
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(prefix="/tenants/{tenant_id}/llm", tags=["LLM"])

ManageLLM = Annotated[TenantMembership, Depends(require(Permission.LLM_MANAGE))]
ReadMetrics = Annotated[TenantMembership, Depends(require(Permission.METRICS_READ))]


class ProfileCreate(ProfileSettings):
    api_key: str | None = Field(
        default=None, min_length=8, max_length=4000, description="Jamais réaffichée."
    )


class ProfileUpdate(ProfileSettings):
    api_key: str | None = Field(
        default=None, min_length=8, max_length=4000, description="Absente : clé gardée."
    )


class KeyUpdate(BaseModel):
    api_key: str = Field(min_length=8, max_length=4000)


class Assignment(BaseModel):
    profile_ids: list[UUID] = Field(max_length=profiles.MAX_CHAIN)


class Usage(BaseModel):
    profile_id: UUID | None
    calls: int
    prompt_tokens: int
    completion_tokens: int
    cost: float
    invalid_outputs: int


def _secrets(request: Request) -> SecretStore:
    store: SecretStore | None = request.app.state.secrets
    if store is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "coffre de secrets non configuré")
    return store


@router.post("/profiles", status_code=status.HTTP_201_CREATED)
async def create_profile(
    tenant_id: UUID,
    body: ProfileCreate,
    membership: ManageLLM,
    identity: RecentIdentityDep,
    db: DbDep,
    request: Request,
) -> Profile:
    """Crée un profil, désactivé jusqu'à sa vérification."""
    settings = ProfileSettings.model_validate(body.model_dump(exclude={"api_key"}))
    # Préproduction et production : pas de serveur de modèles sur une adresse interne.
    hosted = request.app.state.settings.app_env is not Environment.DEVELOPMENT
    await profiles.check_endpoint(settings.base_url, hosted=hosted)
    return await profiles.create_profile(
        db,
        _secrets(request),
        tenant_id,
        Actor(type="user", id=identity.user_id),
        settings,
        body.api_key,
    )


@router.patch("/profiles/{profile_id}")
async def update_profile(
    tenant_id: UUID, profile_id: UUID, body: ProfileUpdate, membership: ManageLLM,
    identity: RecentIdentityDep, db: DbDep, request: Request,
) -> Profile:  # fmt: skip
    """Modifie un profil. Changer de fournisseur, de modèle, d'adresse ou de clé le désactive
    jusqu'à une nouvelle vérification."""
    settings = ProfileSettings.model_validate(body.model_dump(exclude={"api_key"}))
    hosted = request.app.state.settings.app_env is not Environment.DEVELOPMENT
    await profiles.check_endpoint(settings.base_url, hosted=hosted)
    return await profiles.update_profile(
        db, _secrets(request), tenant_id, Actor(type="user", id=identity.user_id),
        profile_id, settings, body.api_key,
    )  # fmt: skip


@router.get("/profiles")
async def list_profiles(
    tenant_id: UUID, membership: ManageLLM, identity: IdentityDep, db: DbDep
) -> list[Profile]:
    return await profiles.list_profiles(db, tenant_id, identity.user_id)


@router.put("/profiles/{profile_id}/key", status_code=status.HTTP_204_NO_CONTENT)
async def replace_key(
    tenant_id: UUID, profile_id: UUID, body: KeyUpdate, membership: ManageLLM,
    identity: RecentIdentityDep, db: DbDep, request: Request,
) -> Response:  # fmt: skip
    await profiles.replace_key(
        db,
        _secrets(request),
        tenant_id,
        Actor(type="user", id=identity.user_id),
        profile_id,
        body.api_key,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/profiles/{profile_id}/confirm-raw-samples", status_code=status.HTTP_204_NO_CONTENT)
async def confirm_raw_samples(
    tenant_id: UUID, profile_id: UUID, membership: ManageLLM, identity: RecentIdentityDep, db: DbDep
) -> Response:
    """Autorise l'envoi d'échantillons bruts à ce profil (modèle auto-hébergé ou contrat)."""
    await profiles.confirm_raw_samples(
        db, tenant_id, Actor(type="user", id=identity.user_id), profile_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/profiles/{profile_id}/verify")
async def verify(
    tenant_id: UUID,
    profile_id: UUID,
    membership: ManageLLM,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
) -> dict[str, Any]:
    """Test de connexion et de capacités ; le profil n'est activé que s'il passe."""
    client: LLMClient = request.app.state.llm_client
    return await verify_profile(
        db,
        _secrets(request),
        client,
        tenant_id,
        Actor(type="user", id=identity.user_id),
        profile_id,
    )


@router.delete("/profiles/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_profile(
    tenant_id: UUID,
    profile_id: UUID,
    membership: ManageLLM,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
) -> Response:
    await profiles.delete_profile(
        db, _secrets(request), tenant_id, Actor(type="user", id=identity.user_id), profile_id
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/assignments")
async def list_assignments(
    tenant_id: UUID, membership: ManageLLM, identity: IdentityDep, db: DbDep
) -> dict[str, list[UUID]]:
    """Chaîne de profils de chaque tâche affectée, dans l'ordre de repli."""
    return await profiles.assignments(db, tenant_id, identity.user_id)


@router.put("/assignments/{task}", status_code=status.HTTP_204_NO_CONTENT)
async def assign(
    tenant_id: UUID,
    task: Task,
    body: Assignment,
    membership: ManageLLM,
    identity: IdentityDep,
    db: DbDep,
) -> Response:
    """Chaîne de profils pour une tâche, dans l'ordre de repli."""
    await profiles.assign(
        db, tenant_id, Actor(type="user", id=identity.user_id), task, body.profile_ids
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/usage")
async def usage(
    tenant_id: UUID, membership: ReadMetrics, identity: IdentityDep, db: DbDep
) -> list[Usage]:
    """Consommation du mois par profil : appels, jetons, coût estimé (payé au fournisseur)."""
    async with db.tenant(tenant_id, identity.user_id) as conn:
        cur = await conn.execute(
            """
            select profile_id, count(*) as calls, coalesce(sum(prompt_tokens), 0) as prompt_tokens,
                   coalesce(sum(completion_tokens), 0) as completion_tokens,
                   coalesce(sum(cost), 0)::float as cost,
                   count(*) filter (where status = 'invalid_output') as invalid_outputs
            from app.llm_calls
            where created_at >= date_trunc('month', now())
            group by profile_id
            order by cost desc
            """
        )
        return [Usage.model_validate(row) for row in await cur.fetchall()]
