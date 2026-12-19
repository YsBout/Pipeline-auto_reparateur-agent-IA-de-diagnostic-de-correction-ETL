"""Profils LLM du tenant et affectation par tâche (chapitre 5)."""

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from psycopg import errors
from pydantic import BaseModel, Field, StringConstraints, model_validator

from autorepair_core import network
from autorepair_core.db import Connection, Database, fetch_one
from autorepair_core.privacy.masking import PrivacyLevel
from autorepair_core.secrets import SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

Provider = Literal[
    "openai", "anthropic", "gemini", "mistral", "cohere", "azure", "bedrock", "vertex_ai",
    "openrouter", "openai_compatible", "ollama", "lm_studio",
]  # fmt: skip
# Serveurs de modèles installés chez le client : adresse par défaut, aucune clé nécessaire.
LOCAL_SERVERS: dict[str, str] = {
    "ollama": "http://localhost:11434",
    "lm_studio": "http://localhost:1234/v1",
}
Task = Literal[
    "qualification", "fix_generation", "explanation", "embeddings",
    # Agents spécialisés (docs/SYSTEME_MULTI_AGENT.md) : relecteur et analyste de données.
    "review", "data_analysis",
]  # fmt: skip
Retention = Literal["30d", "zero"]

MAX_CHAIN = 5


class ProfileError(Exception):
    pass


class ProfileNameTakenError(ProfileError):
    pass


class ProfileNotFoundError(ProfileError):
    pass


class ProfileSettings(BaseModel):
    """Paramètres réglables d'un profil (chapitre 5)."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    provider: Provider
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    base_url: Annotated[str, StringConstraints(max_length=500, pattern=r"^https?://")] | None = None
    temperature: float = Field(default=0, ge=0, le=2)
    max_tokens: int = Field(default=4000, ge=1, le=200_000)
    timeout_seconds: int = Field(default=60, ge=1, le=600)
    max_retries: int = Field(default=2, ge=0, le=5)
    monthly_token_budget: int | None = Field(default=None, gt=0)
    monthly_cost_budget: float | None = Field(default=None, gt=0)
    requests_per_minute: int | None = Field(default=None, gt=0)
    privacy_level: PrivacyLevel = "masked"
    retention: Retention = "30d"

    @model_validator(mode="after")
    def _compatible_endpoint(self) -> "ProfileSettings":
        if self.provider == "openai_compatible" and not self.base_url:
            raise ValueError("un endpoint compatible OpenAI exige une URL de base")
        if self.provider in LOCAL_SERVERS and not self.base_url:
            self.base_url = LOCAL_SERVERS[self.provider]
        return self


async def check_endpoint(
    base_url: str | None, *, hosted: bool, resolver: network.Resolver | None = None
) -> None:
    """Plateforme hébergée (préproduction, production) : l'URL d'un modèle vise un service
    joignable par Internet, en HTTPS. `localhost`, une adresse privée, ou un nom qui s'y résout,
    y désigneraient les serveurs de la plateforme elle-même. En développement, Ollama ou
    LM Studio tournent sur le poste, en HTTP local."""
    if base_url is None or not hosted:
        return
    try:
        await network.ensure_public_url(base_url, resolver)
    except network.InternalAddressError as exc:
        raise ProfileError(str(exc)) from exc


class Profile(ProfileSettings):
    id: UUID
    has_secret: bool
    enabled: bool
    verified_at: datetime | None
    verification: dict[str, Any] | None
    created_at: datetime


def secret_name(profile_id: UUID) -> str:
    return f"llm.{profile_id}"


async def create_profile(
    db: Database,
    secrets: SecretStore,
    tenant_id: UUID,
    actor: Actor,
    settings: ProfileSettings,
    api_key: str | None,
) -> Profile:
    """Crée un profil désactivé : il ne sert qu'après vérification (chapitre 5)."""
    if settings.privacy_level == "raw":
        raise ProfileError("l'échantillon brut se confirme à part, par un administrateur")
    profile_id = uuid4()
    if api_key:
        await secrets.put(tenant_id, actor, secret_name(profile_id), api_key)
    try:
        async with db.tenant(tenant_id, actor.id) as conn:
            cur = await conn.execute(
                """
                insert into app.llm_profiles
                  (id, tenant_id, name, provider, model, base_url, secret_name, temperature,
                   max_tokens, timeout_seconds, max_retries, monthly_token_budget,
                   monthly_cost_budget, requests_per_minute, privacy_level, retention)
                values (%s, app.current_tenant_id(), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s)
                returning id, name, provider, model, base_url, temperature::float, max_tokens,
                  timeout_seconds, max_retries, monthly_token_budget,
                  monthly_cost_budget::float, requests_per_minute, privacy_level, retention,
                  secret_name is not null as has_secret, enabled, verified_at, verification,
                  created_at
                """,
                (
                    profile_id, settings.name, settings.provider, settings.model,
                    settings.base_url, secret_name(profile_id) if api_key else None,
                    settings.temperature, settings.max_tokens, settings.timeout_seconds,
                    settings.max_retries, settings.monthly_token_budget,
                    settings.monthly_cost_budget, settings.requests_per_minute,
                    settings.privacy_level, settings.retention,
                ),
            )  # fmt: skip
            profile = Profile.model_validate(await fetch_one(cur))
            await audit.record(
                conn,
                actor,
                "llm_profile.created",
                "llm_profile",
                profile_id,
                {
                    "provider": settings.provider,
                    "model": settings.model,
                    "privacy": settings.privacy_level,
                },
            )
    except errors.UniqueViolation as exc:
        await secrets.delete(tenant_id, actor, secret_name(profile_id))
        raise ProfileNameTakenError(settings.name) from exc
    return profile


async def list_profiles(db: Database, tenant_id: UUID, user_id: UUID) -> list[Profile]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select id, name, provider, model, base_url, temperature::float, max_tokens, "
            "timeout_seconds, max_retries, monthly_token_budget, monthly_cost_budget::float, "
            "requests_per_minute, privacy_level, retention, secret_name is not null as has_secret, "
            "enabled, verified_at, verification, created_at from app.llm_profiles order by name"
        )
        return [Profile.model_validate(row) for row in await cur.fetchall()]


async def get_profile(conn: Connection, profile_id: UUID) -> Profile:
    query = (
        "select id, name, provider, model, base_url, temperature::float, max_tokens, "
        "timeout_seconds, max_retries, monthly_token_budget, monthly_cost_budget::float, "
        "requests_per_minute, privacy_level, retention, secret_name is not null as has_secret, "
        "enabled, verified_at, verification, created_at from app.llm_profiles where id = %s"
    )
    cur = await conn.execute(query, (profile_id,))
    row = await cur.fetchone()
    if row is None:
        raise ProfileNotFoundError(profile_id)
    return Profile.model_validate(row)


async def replace_key(
    db: Database,
    secrets: SecretStore,
    tenant_id: UUID,
    actor: Actor,
    profile_id: UUID,
    api_key: str,
) -> None:
    """Changement de clé : le profil repasse par la vérification avant de resservir."""
    async with db.tenant(tenant_id, actor.id) as conn:
        await get_profile(conn, profile_id)
    await secrets.put(tenant_id, actor, secret_name(profile_id), api_key)
    async with db.tenant(tenant_id, actor.id) as conn:
        await conn.execute(
            "update app.llm_profiles set secret_name = %s, enabled = false, verified_at = null, "
            "updated_at = now() where id = %s",
            (secret_name(profile_id), profile_id),
        )
        await audit.record(conn, actor, "llm_profile.key_replaced", "llm_profile", profile_id)


# Réglages qui changent le modèle appelé : le profil repasse par la vérification.
_ENDPOINT_FIELDS = ("provider", "model", "base_url")


async def update_profile(
    db: Database,
    secrets: SecretStore,
    tenant_id: UUID,
    actor: Actor,
    profile_id: UUID,
    settings: ProfileSettings,
    api_key: str | None,
) -> Profile:
    """Modifie les réglages d'un profil ; une clé donnée remplace l'ancienne, sinon elle est
    gardée. Changer de fournisseur, de modèle, d'adresse ou de clé désactive le profil jusqu'à
    une nouvelle vérification. L'échantillon brut reste soumis à sa confirmation à part."""
    async with db.tenant(tenant_id, actor.id) as conn:
        before = await get_profile(conn, profile_id)
    if settings.privacy_level == "raw" and before.privacy_level != "raw":
        raise ProfileError("l'échantillon brut se confirme à part, par un administrateur")
    changed = [
        name
        for name in ProfileSettings.model_fields
        if getattr(before, name) != getattr(settings, name)
    ]
    reverify = bool(api_key) or any(name in changed for name in _ENDPOINT_FIELDS)
    if api_key:
        await secrets.put(tenant_id, actor, secret_name(profile_id), api_key)
    try:
        async with db.tenant(tenant_id, actor.id) as conn:
            await conn.execute(
                """
                update app.llm_profiles set
                  name = %s, provider = %s, model = %s, base_url = %s, temperature = %s,
                  max_tokens = %s, timeout_seconds = %s, max_retries = %s,
                  monthly_token_budget = %s, monthly_cost_budget = %s, requests_per_minute = %s,
                  privacy_level = %s, retention = %s,
                  secret_name = case when %s then %s else secret_name end,
                  enabled = enabled and not %s,
                  verified_at = case when %s then null else verified_at end,
                  updated_at = now()
                where id = %s
                """,
                (
                    settings.name, settings.provider, settings.model, settings.base_url,
                    settings.temperature, settings.max_tokens, settings.timeout_seconds,
                    settings.max_retries, settings.monthly_token_budget,
                    settings.monthly_cost_budget, settings.requests_per_minute,
                    settings.privacy_level, settings.retention,
                    bool(api_key), secret_name(profile_id), reverify, reverify, profile_id,
                ),
            )  # fmt: skip
            await audit.record(
                conn,
                actor,
                "llm_profile.updated",
                "llm_profile",
                profile_id,
                {"changed": changed, "key_replaced": bool(api_key), "reverify": reverify},
            )
            return await get_profile(conn, profile_id)
    except errors.UniqueViolation as exc:
        raise ProfileNameTakenError(settings.name) from exc


async def confirm_raw_samples(
    db: Database, tenant_id: UUID, actor: Actor, profile_id: UUID
) -> None:
    """Niveau « échantillon brut » : réservé aux modèles auto-hébergés ou couverts par un
    contrat de confidentialité, sur confirmation explicite d'un administrateur."""
    async with db.tenant(tenant_id, actor.id) as conn:
        await get_profile(conn, profile_id)
        await conn.execute(
            "update app.llm_profiles set privacy_level = 'raw', raw_confirmed_by = %s, "
            "updated_at = now() where id = %s",
            (actor.id, profile_id),
        )
        await audit.record(
            conn, actor, "llm_profile.raw_samples_confirmed", "llm_profile", profile_id
        )


async def delete_profile(
    db: Database, secrets: SecretStore, tenant_id: UUID, actor: Actor, profile_id: UUID
) -> None:
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute("delete from app.llm_profiles where id = %s", (profile_id,))
        if cur.rowcount == 0:
            raise ProfileNotFoundError(profile_id)
        await audit.record(conn, actor, "llm_profile.deleted", "llm_profile", profile_id)
    await secrets.delete(tenant_id, actor, secret_name(profile_id))


async def assign(
    db: Database, tenant_id: UUID, actor: Actor, task: Task, chain: list[UUID]
) -> None:
    """Chaîne de repli pour une tâche : le premier profil, puis les suivants s'il échoue
    ou dépasse son budget."""
    if len(chain) > MAX_CHAIN or len(set(chain)) != len(chain):
        raise ProfileError(f"chaîne de {MAX_CHAIN} profils distincts au plus")
    async with db.tenant(tenant_id, actor.id) as conn:
        for profile_id in chain:
            await get_profile(conn, profile_id)
        await conn.execute("delete from app.llm_assignments where task = %s", (task,))
        for position, profile_id in enumerate(chain):
            await conn.execute(
                "insert into app.llm_assignments (tenant_id, task, position, profile_id) "
                "values (app.current_tenant_id(), %s, %s, %s)",
                (task, position, profile_id),
            )
        await audit.record(
            conn,
            actor,
            "llm.assignment_changed",
            "llm_assignment",
            task,
            {"chain": [str(p) for p in chain]},
        )


async def assignments(db: Database, tenant_id: UUID, user_id: UUID) -> dict[str, list[UUID]]:
    """Chaîne de profils de chaque tâche, dans l'ordre de repli."""
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select task, profile_id from app.llm_assignments order by task, position"
        )
        chains: dict[str, list[UUID]] = {}
        for row in await cur.fetchall():
            chains.setdefault(row["task"], []).append(row["profile_id"])
    return chains


# Tâches dont un profil d'agent peut choisir les modèles ; pas les embeddings, qui doivent
# rester ceux de toute la mémoire d'incidents.
AGENT_PROFILE_TASKS: tuple[Task, ...] = (
    "qualification", "data_analysis", "fix_generation", "review", "explanation",
)  # fmt: skip


async def chain_for(
    conn: Connection, task: Task, agent_profile_id: UUID | None = None
) -> list[Profile]:
    """Profils actifs de la chaîne, dans l'ordre. Avec un profil d'agent qui a choisi ses
    modèles pour cette tâche : ceux-là d'abord, puis la chaîne du tenant en repli."""
    cur = await conn.execute(
        """
        select id, name, provider, model, base_url, temperature::float, max_tokens, timeout_seconds,
          max_retries, monthly_token_budget, monthly_cost_budget::float, requests_per_minute,
          privacy_level, retention, secret_name is not null as has_secret, enabled, verified_at,
          verification, created_at
        from app.llm_assignments a join app.llm_profiles p on p.id = a.profile_id
        where a.task = %s and p.enabled
        order by a.position
        """,
        (task,),
    )
    tenant = [Profile.model_validate(row) for row in await cur.fetchall()]
    if agent_profile_id is None or task not in AGENT_PROFILE_TASKS:
        return tenant
    cur = await conn.execute(
        """
        select id, name, provider, model, base_url, temperature::float, max_tokens, timeout_seconds,
          max_retries, monthly_token_budget, monthly_cost_budget::float, requests_per_minute,
          privacy_level, retention, secret_name is not null as has_secret, enabled, verified_at,
          verification, created_at
        from app.agent_profile_models m join app.llm_profiles p on p.id = m.profile_id
        where m.agent_profile_id = %s and m.task = %s and p.enabled
        order by m.position
        """,
        (agent_profile_id, task),
    )
    chosen = [Profile.model_validate(row) for row in await cur.fetchall()]
    ids = {p.id for p in chosen}
    return [*chosen, *(p for p in tenant if p.id not in ids)]
