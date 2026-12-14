"""Pipelines surveillés, niveaux d'autonomie et arrêt d'urgence (F-26, F-27)."""

from datetime import datetime
from enum import IntEnum
from typing import Literal
from uuid import UUID

from psycopg import errors
from pydantic import BaseModel

from autorepair_core.db import Connection, Database, fetch_one
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

Orchestrator = Literal["airflow", "prefect", "dagster", "dbt", "webhook"]
GitProvider = Literal["github"]


class AutonomyLevel(IntEnum):
    OBSERVATION = 0
    SUGGESTION = 1
    LIGHT_VALIDATION = 2
    AUTO_APPLY = 3


# Niveaux ouverts au MVP (chapitre 3, F-26) ; 2 et 3 viendront ensuite.
AVAILABLE_AUTONOMY_LEVELS = frozenset({AutonomyLevel.OBSERVATION, AutonomyLevel.SUGGESTION})
DEFAULT_AUTONOMY_LEVEL = AutonomyLevel.SUGGESTION


class PipelineError(Exception):
    pass


class PipelineExistsError(PipelineError):
    pass


class PipelineNotFoundError(PipelineError):
    pass


class AutonomyNotAvailableError(PipelineError):
    pass


class PipelineDeletionRefusedError(PipelineError):
    pass


class Pipeline(BaseModel):
    id: UUID
    name: str
    orchestrator: Orchestrator
    external_id: str
    repository: str | None
    # Hébergeur du dépôt (F-06) : GitHub, chemin `owner/repo`.
    git_provider: GitProvider = "github"
    autonomy_level: AutonomyLevel
    agent_paused: bool
    # Connecteur d'orchestrateur (F-03) et source en lecture seule (F-07) rattachés.
    connector_id: UUID | None = None
    source_connector_id: UUID | None = None
    # Profil d'agent du pipeline (docs/SYSTEME_MULTI_AGENT.md) ; None : réglages du tenant.
    agent_profile_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


def _check_autonomy(level: AutonomyLevel) -> None:
    if level not in AVAILABLE_AUTONOMY_LEVELS:
        raise AutonomyNotAvailableError(level)


async def create_pipeline(
    db: Database,
    tenant_id: UUID,
    actor: Actor,
    *,
    name: str,
    orchestrator: Orchestrator,
    external_id: str,
    repository: str | None = None,
    autonomy_level: AutonomyLevel = DEFAULT_AUTONOMY_LEVEL,
) -> Pipeline:
    _check_autonomy(autonomy_level)
    try:
        async with db.tenant(tenant_id, actor.id) as conn:
            pipeline = await _insert(
                conn, name, orchestrator, external_id, repository, autonomy_level
            )
            await audit.record(
                conn,
                actor,
                "pipeline.created",
                "pipeline",
                pipeline.id,
                {"orchestrator": orchestrator, "external_id": external_id},
            )
    except errors.UniqueViolation as exc:
        raise PipelineExistsError(external_id) from exc
    return pipeline


async def register_from_event(
    conn: Connection, actor: Actor, orchestrator: Orchestrator, external_id: str, name: str
) -> Pipeline:
    """Pipeline connu, ou créé au premier événement reçu avec le niveau par défaut."""
    cur = await conn.execute(
        "select id, name, orchestrator, external_id, repository, git_provider, autonomy_level, "
        "agent_paused, connector_id, source_connector_id, agent_profile_id, created_at, updated_at "
        "from app.pipelines where orchestrator = %s and external_id = %s",
        (orchestrator, external_id),
    )
    row = await cur.fetchone()
    if row is not None:
        return Pipeline.model_validate(row)
    cur = await conn.execute(
        """
        insert into app.pipelines (tenant_id, name, orchestrator, external_id)
        values (app.current_tenant_id(), %s, %s, %s)
        on conflict (tenant_id, orchestrator, external_id)
          do update set updated_at = app.pipelines.updated_at
        returning id, name, orchestrator, external_id, repository, git_provider, autonomy_level,
          agent_paused, connector_id, source_connector_id, agent_profile_id, created_at, updated_at
        """,
        (name, orchestrator, external_id),
    )
    pipeline = Pipeline.model_validate(await fetch_one(cur))
    await audit.record(
        conn,
        actor,
        "pipeline.registered",
        "pipeline",
        pipeline.id,
        {"orchestrator": orchestrator, "external_id": external_id},
    )
    return pipeline


async def list_pipelines(db: Database, tenant_id: UUID, user_id: UUID) -> list[Pipeline]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select id, name, orchestrator, external_id, repository, git_provider, autonomy_level, "
            "agent_paused, connector_id, source_connector_id, agent_profile_id, created_at, "
            "updated_at "
            "from app.pipelines order by name"
        )
        return [Pipeline.model_validate(row) for row in await cur.fetchall()]


async def update_pipeline(
    db: Database,
    tenant_id: UUID,
    actor: Actor,
    pipeline_id: UUID,
    *,
    name: str | None = None,
    repository: str | None = None,
    git_provider: GitProvider | None = None,
    autonomy_level: AutonomyLevel | None = None,
    agent_paused: bool | None = None,
) -> Pipeline:
    if autonomy_level is not None:
        _check_autonomy(autonomy_level)
    async with db.tenant(tenant_id, actor.id) as conn:
        before = await _get(conn, pipeline_id)
        cur = await conn.execute(
            """
            update app.pipelines set
              name = coalesce(%(name)s, name),
              repository = coalesce(%(repository)s, repository),
              git_provider = coalesce(%(git_provider)s, git_provider),
              autonomy_level = coalesce(%(autonomy_level)s, autonomy_level),
              agent_paused = coalesce(%(agent_paused)s, agent_paused),
              updated_at = now()
            where id = %(id)s
            returning id, name, orchestrator, external_id, repository, git_provider, autonomy_level,
              agent_paused, connector_id, source_connector_id, agent_profile_id, created_at,
              updated_at
            """,
            {
                "id": pipeline_id,
                "name": name,
                "repository": repository,
                "git_provider": git_provider,
                "autonomy_level": None if autonomy_level is None else int(autonomy_level),
                "agent_paused": agent_paused,
            },
        )
        after = Pipeline.model_validate(await fetch_one(cur))
        changes = {
            field: {"avant": getattr(before, field), "après": getattr(after, field)}
            for field in ("name", "repository", "git_provider", "autonomy_level", "agent_paused")
            if getattr(before, field) != getattr(after, field)
        }
        if changes:
            await audit.record(conn, actor, "pipeline.updated", "pipeline", pipeline_id, changes)
    return after


# Un correctif dans ces états attend un humain ou sa vérification : on ne l'efface pas.
_PENDING_STATUSES = ("awaiting_validation", "verifying")


async def delete_pipeline(
    db: Database, tenant_id: UUID, actor: Actor, pipeline_id: UUID
) -> dict[str, int]:
    """Supprime un pipeline et tout ce qui en dépend (incidents, correctifs, exécutions,
    contrats de données, bancs d'essai : cascade en base). Refusé tant qu'un correctif attend
    une décision ou sa vérification. Un canal de notification qui ne suivait que ce pipeline
    est désactivé (une liste vide voudrait dire « tous les pipelines »). Le journal d'audit et
    la mémoire d'incidents restent."""
    async with db.tenant(tenant_id, actor.id) as conn:
        pipeline = await _get(conn, pipeline_id)
        cur = await conn.execute(
            """
            select count(*) as incidents,
                   count(*) filter (where status = any(%s)) as pending,
                   (select count(*) from app.runs where pipeline_id = %s) as runs
            from app.incidents where pipeline_id = %s
            """,
            (list(_PENDING_STATUSES), pipeline_id, pipeline_id),
        )
        counts = await fetch_one(cur)
        if counts["pending"]:
            raise PipelineDeletionRefusedError(
                "un correctif de ce pipeline attend une décision ou sa vérification : "
                "approuvez-le ou rejetez-le d'abord"
            )
        cur = await conn.execute(
            """
            update app.notification_channels
            set enabled = false
            where pipeline_ids = array[%s::uuid] and enabled
            returning id
            """,
            (pipeline_id,),
        )
        disabled = len(await cur.fetchall())
        await conn.execute(
            """
            update app.notification_channels
            set pipeline_ids = array_remove(pipeline_ids, %s::uuid)
            where %s::uuid = any(pipeline_ids) and cardinality(pipeline_ids) > 1
            """,
            (pipeline_id, pipeline_id),
        )
        await conn.execute("delete from app.pipelines where id = %s", (pipeline_id,))
        summary = {
            "incidents": counts["incidents"],
            "runs": counts["runs"],
            "channels_disabled": disabled,
        }
        await audit.record(
            conn, actor, "pipeline.deleted", "pipeline", pipeline_id,
            {"name": pipeline.name, "external_id": pipeline.external_id, **summary},
        )  # fmt: skip
    return summary


async def set_tenant_agent_paused(
    db: Database, tenant_id: UUID, actor: Actor, paused: bool
) -> None:
    """Arrêt d'urgence de l'agent pour tout le tenant (F-27)."""
    async with db.tenant(tenant_id, actor.id) as conn:
        await conn.execute("update app.tenants set agent_paused = %s", (paused,))
        await audit.record(
            conn, actor, "agent.paused" if paused else "agent.resumed", "tenant", tenant_id
        )


async def agent_is_active(
    conn: Connection, pipeline_id: UUID, incident_id: UUID | None = None
) -> bool:
    """Faux si l'arrêt d'urgence est actif pour le tenant ou pour ce pipeline, ou si l'agent
    est mis en pause sur cet incident."""
    cur = await conn.execute(
        """
        select not (t.agent_paused or p.agent_paused or coalesce(
                 (select i.agent_paused_at is not null from app.incidents i where i.id = %s),
                 false)) as active
        from app.pipelines p join app.tenants t on t.id = p.tenant_id
        where p.id = %s
        """,
        (incident_id, pipeline_id),
    )
    row = await cur.fetchone()
    return bool(row and row["active"])


async def _insert(
    conn: Connection,
    name: str,
    orchestrator: Orchestrator,
    external_id: str,
    repository: str | None,
    autonomy_level: AutonomyLevel,
) -> Pipeline:
    cur = await conn.execute(
        """
        insert into app.pipelines
          (tenant_id, name, orchestrator, external_id, repository, autonomy_level)
        values (app.current_tenant_id(), %s, %s, %s, %s, %s)
        returning id, name, orchestrator, external_id, repository, git_provider, autonomy_level,
          agent_paused, connector_id, source_connector_id, agent_profile_id, created_at, updated_at
        """,
        (name, orchestrator, external_id, repository, int(autonomy_level)),
    )
    return Pipeline.model_validate(await fetch_one(cur))


async def _get(conn: Connection, pipeline_id: UUID) -> Pipeline:
    cur = await conn.execute(
        "select id, name, orchestrator, external_id, repository, git_provider, autonomy_level, "
        "agent_paused, connector_id, source_connector_id, agent_profile_id, created_at, updated_at "
        "from app.pipelines where id = %s",
        (pipeline_id,),
    )
    row = await cur.fetchone()
    if row is None:
        raise PipelineNotFoundError(pipeline_id)
    return Pipeline.model_validate(row)
