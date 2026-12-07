"""Profils d'agent par pipeline (docs/SYSTEME_MULTI_AGENT.md, étape 5).

Un profil nommé fixe, pour les pipelines auxquels il est affecté, le moteur de l'agent et ses
agents spécialisés actifs. Le reste de la politique (seuils, budgets, conservation, validation)
reste celui du tenant. Un pipeline sans profil suit la politique du tenant, comme avant.
"""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from psycopg import errors
from pydantic import BaseModel, Field, StringConstraints

from autorepair_core.administration import Policy, SpecialistKey, policy_for
from autorepair_core.db import Connection, Database, fetch_one
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

ProfileName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class AgentProfileSettings(BaseModel):
    name: ProfileName
    agent_engine: Literal["state_graph", "llm"] = "state_graph"
    specialist_agents: list[SpecialistKey] = Field(default_factory=list, max_length=10)


class AgentProfile(AgentProfileSettings):
    id: UUID
    # Pipelines qui suivent ce profil.
    pipeline_ids: list[UUID] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class AgentProfileError(Exception):
    pass


class AgentProfileNameTakenError(AgentProfileError):
    pass


class AgentProfileNotFoundError(AgentProfileError):
    pass


# Requêtes écrites en entier : aucun fragment SQL n'est assemblé à l'exécution.
_LIST = """
    select p.id, p.name, p.agent_engine, p.specialist_agents, p.created_at, p.updated_at,
           coalesce((select array_agg(pl.id order by pl.name) from app.pipelines pl
                     where pl.agent_profile_id = p.id), '{}') as pipeline_ids
    from app.agent_profiles p
    order by p.name
"""
_ONE = """
    select p.id, p.name, p.agent_engine, p.specialist_agents, p.created_at, p.updated_at,
           coalesce((select array_agg(pl.id order by pl.name) from app.pipelines pl
                     where pl.agent_profile_id = p.id), '{}') as pipeline_ids
    from app.agent_profiles p
    where p.id = %s
"""


async def list_agent_profiles(db: Database, tenant_id: UUID, user_id: UUID) -> list[AgentProfile]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(_LIST)
        return [AgentProfile.model_validate(row) for row in await cur.fetchall()]


async def _get(conn: Connection, profile_id: UUID) -> AgentProfile:
    cur = await conn.execute(_ONE, (profile_id,))
    row = await cur.fetchone()
    if row is None:
        raise AgentProfileNotFoundError(profile_id)
    return AgentProfile.model_validate(row)


async def create_agent_profile(
    db: Database, tenant_id: UUID, actor: Actor, settings: AgentProfileSettings
) -> AgentProfile:
    try:
        async with db.tenant(tenant_id, actor.id) as conn:
            cur = await conn.execute(
                """
                insert into app.agent_profiles (tenant_id, name, agent_engine, specialist_agents)
                values (app.current_tenant_id(), %s, %s, %s)
                returning id
                """,
                (settings.name, settings.agent_engine, sorted(set(settings.specialist_agents))),
            )
            profile = await _get(conn, (await fetch_one(cur))["id"])
            await audit.record(
                conn, actor, "agent_profile.created", "agent_profile", profile.id,
                settings.model_dump(),
            )  # fmt: skip
    except errors.UniqueViolation as exc:
        raise AgentProfileNameTakenError(settings.name) from exc
    return profile


async def update_agent_profile(
    db: Database, tenant_id: UUID, actor: Actor, profile_id: UUID, settings: AgentProfileSettings
) -> AgentProfile:
    try:
        async with db.tenant(tenant_id, actor.id) as conn:
            before = await _get(conn, profile_id)
            await conn.execute(
                """
                update app.agent_profiles
                set name = %s, agent_engine = %s, specialist_agents = %s, updated_at = now()
                where id = %s
                """,
                (
                    settings.name,
                    settings.agent_engine,
                    sorted(set(settings.specialist_agents)),
                    profile_id,
                ),
            )
            after = await _get(conn, profile_id)
            changed = {
                name: {"avant": getattr(before, name), "apres": getattr(after, name)}
                for name in AgentProfileSettings.model_fields
                if getattr(before, name) != getattr(after, name)
            }
            await audit.record(
                conn, actor, "agent_profile.updated", "agent_profile", profile_id, changed
            )
    except errors.UniqueViolation as exc:
        raise AgentProfileNameTakenError(settings.name) from exc
    return after


async def delete_agent_profile(
    db: Database, tenant_id: UUID, actor: Actor, profile_id: UUID
) -> None:
    """Ses pipelines reviennent aux réglages du tenant (clé étrangère « on delete set null »)."""
    async with db.tenant(tenant_id, actor.id) as conn:
        profile = await _get(conn, profile_id)
        await conn.execute("delete from app.agent_profiles where id = %s", (profile_id,))
        await audit.record(
            conn, actor, "agent_profile.deleted", "agent_profile", profile_id,
            {"name": profile.name, "pipelines": [str(p) for p in profile.pipeline_ids]},
        )  # fmt: skip


async def assign_agent_profile(
    db: Database, tenant_id: UUID, actor: Actor, pipeline_id: UUID, profile_id: UUID | None
) -> None:
    """Profil suivi par le pipeline ; None : retour aux réglages du tenant."""
    async with db.tenant(tenant_id, actor.id) as conn:
        if profile_id is not None:
            await _get(conn, profile_id)
        cur = await conn.execute(
            "update app.pipelines set agent_profile_id = %s, updated_at = now() "
            "where id = %s returning id",
            (profile_id, pipeline_id),
        )
        if await cur.fetchone() is None:
            raise AgentProfileNotFoundError(pipeline_id)
        await audit.record(
            conn, actor, "pipeline.agent_profile_set", "pipeline", pipeline_id,
            {"agent_profile_id": str(profile_id) if profile_id else None},
        )  # fmt: skip


async def policy_for_pipeline(conn: Connection, pipeline_id: UUID) -> Policy:
    """Politique qui s'applique à un pipeline : celle du tenant, avec le moteur et les agents
    spécialisés de son profil d'agent s'il en a un."""
    policy = await policy_for(conn)
    cur = await conn.execute(
        """
        select a.agent_engine, a.specialist_agents
        from app.pipelines p join app.agent_profiles a on a.id = p.agent_profile_id
        where p.id = %s
        """,
        (pipeline_id,),
    )
    row = await cur.fetchone()
    if row is None:
        return policy
    return policy.model_copy(
        update={"agent_engine": row["agent_engine"], "specialist_agents": row["specialist_agents"]}
    )
