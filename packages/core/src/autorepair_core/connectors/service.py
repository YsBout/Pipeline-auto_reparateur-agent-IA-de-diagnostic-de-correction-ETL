"""Gestion des connecteurs, sondes de santé, scrutation des orchestrateurs (Airflow, Prefect,
Dagster, dbt Cloud) et relance (F-03, F-04, F-25), sources en lecture seule : PostgreSQL et
fichiers sur stockage S3 (F-07)."""

import asyncio
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from psycopg import errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field, StringConstraints
from sqlglot import exp

from autorepair_core import network
from autorepair_core.config import get_settings
from autorepair_core.connectors import postgres
from autorepair_core.connectors.airflow import AirflowClient, ApiVersion
from autorepair_core.connectors.files import (
    FileSourceError,
    S3FilesConfig,
    S3FileSource,
    file_references,
)
from autorepair_core.connectors.orchestrators import (
    AirflowOrchestrator,
    DagsterClient,
    DagsterConfig,
    DbtCloudClient,
    DbtCloudConfig,
    Orchestrator,
    OrchestratorError,
    PrefectClient,
    PrefectConfig,
)
from autorepair_core.connectors.postgres import PostgresConfig, SourceError
from autorepair_core.db import Connection, Database, fetch_one
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import IngestResult, RunEvent
from autorepair_core.sandbox.job import SampleTable
from autorepair_core.secrets import SecretNotFoundError, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

Kind = Literal["airflow", "prefect", "dagster", "dbt_cloud", "postgres", "s3"]
# Connecteur d'orchestrateur -> valeur `orchestrator` des pipelines qu'il scrute.
ORCHESTRATOR_KINDS: dict[str, str] = {
    "airflow": "airflow",
    "prefect": "prefect",
    "dagster": "dagster",
    "dbt_cloud": "dbt",
}
Health = Literal["unknown", "ok", "error"]
SYSTEM = Actor(type="system")
# Chevauchement de lecture : un run terminé pendant la scrutation précédente n'est pas perdu.
POLL_OVERLAP = timedelta(minutes=5)
FIRST_POLL_WINDOW = timedelta(hours=24)


class ConnectorError(Exception):
    pass


class ConnectorNotFoundError(ConnectorError):
    pass


class AirflowConfig(BaseModel):
    base_url: Annotated[str, StringConstraints(max_length=500, pattern=r"^https?://")]
    api_version: ApiVersion = "v1"
    auth: Literal["basic", "bearer"] = "basic"
    username: Annotated[str, StringConstraints(max_length=200)] | None = None


class Connector(BaseModel):
    id: UUID
    kind: Kind
    name: str
    config: dict[str, Any]
    has_secret: bool
    health: Health
    last_checked_at: datetime | None
    last_error: str | None
    created_at: datetime


def secret_name(connector_id: UUID) -> str:
    return f"connector.{connector_id}"


_CONFIGS: dict[str, type[BaseModel]] = {
    "airflow": AirflowConfig,
    "prefect": PrefectConfig,
    "dagster": DagsterConfig,
    "dbt_cloud": DbtCloudConfig,
    "postgres": PostgresConfig,
    "s3": S3FilesConfig,
}


def _validated_config(kind: str, config: dict[str, Any]) -> dict[str, Any]:
    return _CONFIGS[kind].model_validate(config).model_dump()


def _hosted() -> bool:
    return network.is_hosted(get_settings())


async def refused_target(kind: str, config: dict[str, Any]) -> str | None:
    """Plateforme hébergée : raison du refus d'une cible sur le réseau interne (SSRF), vérifiée
    à l'enregistrement et avant chaque connexion (le DNS du nom peut changer) ; sinon None."""
    if not _hosted():
        return None
    try:
        await network.ensure_public_connector(kind, config)
    except network.InternalAddressError as exc:
        return str(exc)
    return None


async def create_connector(
    db: Database,
    secrets: SecretStore,
    tenant_id: UUID,
    actor: Actor,
    *,
    kind: Kind,
    name: str,
    config: dict[str, Any],
    secret: str | None,
) -> Connector:
    config = _validated_config(kind, config)
    if reason := await refused_target(kind, config):
        raise ConnectorError(reason)
    connector_id = uuid4()
    if secret:
        await secrets.put(tenant_id, actor, secret_name(connector_id), secret)
    try:
        async with db.tenant(tenant_id, actor.id) as conn:
            cur = await conn.execute(
                """
                insert into app.connectors (id, tenant_id, kind, name, config, secret_name)
                values (%s, app.current_tenant_id(), %s, %s, %s, %s)
                returning id, kind, name, config, secret_name is not null as has_secret, health,
                  last_checked_at, last_error, created_at
                """,
                (
                    connector_id,
                    kind,
                    name,
                    Jsonb(config),
                    secret_name(connector_id) if secret else None,
                ),
            )
            connector = Connector.model_validate(await fetch_one(cur))
            await audit.record(
                conn,
                actor,
                "connector.created",
                "connector",
                connector_id,
                {"kind": kind, "name": name},
            )
    except errors.UniqueViolation as exc:
        await secrets.delete(tenant_id, actor, secret_name(connector_id))
        raise ConnectorError(f"nom déjà utilisé : {name}") from exc
    return connector


async def update_connector(
    db: Database,
    secrets: SecretStore,
    tenant_id: UUID,
    actor: Actor,
    connector_id: UUID,
    *,
    name: str,
    config: dict[str, Any],
    secret: str | None,
) -> Connector:
    """Modifie le nom et les réglages d'un connecteur ; un secret donné remplace l'ancien, un
    secret absent le garde. La santé repasse à « inconnue » jusqu'à la prochaine sonde."""
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute("select kind from app.connectors where id = %s", (connector_id,))
        row = await cur.fetchone()
    if row is None:
        raise ConnectorNotFoundError(connector_id)
    config = _validated_config(row["kind"], config)
    if reason := await refused_target(row["kind"], config):
        raise ConnectorError(reason)
    if secret:
        await secrets.put(tenant_id, actor, secret_name(connector_id), secret)
    try:
        async with db.tenant(tenant_id, actor.id) as conn:
            cur = await conn.execute(
                """
                update app.connectors
                set name = %s, config = %s, health = 'unknown', last_error = null,
                    updated_at = now(),
                    secret_name = case when %s then %s else secret_name end
                where id = %s
                returning id, kind, name, config, secret_name is not null as has_secret, health,
                  last_checked_at, last_error, created_at
                """,
                (name, Jsonb(config), bool(secret), secret_name(connector_id), connector_id),
            )
            connector = Connector.model_validate(await fetch_one(cur))
            await audit.record(
                conn,
                actor,
                "connector.updated",
                "connector",
                connector_id,
                {"name": name, "secret_replaced": bool(secret)},
            )
    except errors.UniqueViolation as exc:
        raise ConnectorError(f"nom déjà utilisé : {name}") from exc
    return connector


async def list_connectors(db: Database, tenant_id: UUID, user_id: UUID) -> list[Connector]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select id, kind, name, config, secret_name is not null as has_secret, health, "
            "last_checked_at, last_error, created_at from app.connectors order by name"
        )
        return [Connector.model_validate(row) for row in await cur.fetchall()]


async def delete_connector(
    db: Database, secrets: SecretStore, tenant_id: UUID, actor: Actor, connector_id: UUID
) -> None:
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute("delete from app.connectors where id = %s", (connector_id,))
        if cur.rowcount == 0:
            raise ConnectorNotFoundError(connector_id)
        await audit.record(conn, actor, "connector.deleted", "connector", connector_id)
    await secrets.delete(tenant_id, actor, secret_name(connector_id))


async def attach_pipeline(
    db: Database, tenant_id: UUID, actor: Actor, pipeline_id: UUID, connector_id: UUID | None
) -> None:
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            "update app.pipelines set connector_id = %s, updated_at = now() where id = %s",
            (connector_id, pipeline_id),
        )
        if cur.rowcount == 0:
            raise ConnectorNotFoundError(pipeline_id)
        await audit.record(
            conn,
            actor,
            "pipeline.connector_changed",
            "pipeline",
            pipeline_id,
            {"connector_id": str(connector_id) if connector_id else None},
        )


AirflowFactory = Callable[[AirflowConfig, str | None], AirflowClient]
FileSourceFactory = Callable[[S3FilesConfig, str | None], S3FileSource]
# Orchestrateur d'un connecteur : (genre, configuration, secret) -> client.
OrchestratorFactory = Callable[[str, dict[str, Any], str | None], Orchestrator]


def default_airflow_factory(config: AirflowConfig, secret: str | None) -> AirflowClient:
    if config.auth == "bearer":
        return AirflowClient(config.base_url, api_version=config.api_version, token=secret)
    return AirflowClient(
        config.base_url, api_version=config.api_version, username=config.username, password=secret
    )


def default_orchestrator_factory(
    airflow: AirflowFactory = default_airflow_factory,
) -> OrchestratorFactory:
    def build(kind: str, config: dict[str, Any], secret: str | None) -> Orchestrator:
        if kind == "airflow":
            return AirflowOrchestrator(airflow(AirflowConfig.model_validate(config), secret))
        if kind == "prefect":
            return PrefectClient(PrefectConfig.model_validate(config), secret)
        if kind == "dagster":
            return DagsterClient(DagsterConfig.model_validate(config), secret)
        if kind == "dbt_cloud":
            return DbtCloudClient(DbtCloudConfig.model_validate(config), secret)
        raise ConnectorError(f"pas un orchestrateur : {kind}")

    return build


async def _load(
    db: Database, secrets: SecretStore, tenant_id: UUID, connector_id: UUID
) -> tuple[dict[str, Any], str | None]:
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "select kind, config, secret_name, poll_cursor from app.connectors where id = %s",
            (connector_id,),
        )
        row = await cur.fetchone()
    if row is None:
        raise ConnectorNotFoundError(connector_id)
    try:
        secret = await secrets.get(tenant_id, row["secret_name"]) if row["secret_name"] else None
    except SecretNotFoundError:
        secret = None
    return row, secret


async def _set_health(
    conn: Connection, connector_id: UUID, error: str | None, cursor: datetime | None = None
) -> None:
    # Transition vers l'erreur ou retour à la normale : journalisée, donc notifiée (F-32).
    cur = await conn.execute(
        "select health, name from app.connectors where id = %s", (connector_id,)
    )
    previous = await cur.fetchone()
    if previous is not None and (previous["health"] == "error") != (error is not None):
        await audit.record(
            conn,
            SYSTEM,
            "connector.unhealthy" if error else "connector.recovered",
            "connector",
            connector_id,
            {"name": previous["name"], "error": error},
        )
    await conn.execute(
        """
        update app.connectors
        set health = %s, last_error = %s, last_checked_at = now(),
            poll_cursor = coalesce(%s, poll_cursor), updated_at = now()
        where id = %s
        """,
        ("error" if error else "ok", error, cursor, connector_id),
    )


async def check_connector(
    db: Database, secrets: SecretStore, tenant_id: UUID, connector_id: UUID,
    airflow: AirflowFactory = default_airflow_factory,
    files: FileSourceFactory = S3FileSource,
    orchestrators: OrchestratorFactory | None = None,
) -> Health:  # fmt: skip
    """Sonde de santé (chapitre 11) : jeton expiré, orchestrateur injoignable…"""
    row, secret = await _load(db, secrets, tenant_id, connector_id)
    error = await refused_target(row["kind"], row["config"])
    if error is not None:
        pass  # cible refusée : aucune connexion
    elif row["kind"] in ORCHESTRATOR_KINDS:
        build = orchestrators or default_orchestrator_factory(airflow)
        try:
            client = build(row["kind"], row["config"], secret)
            try:
                await client.check()
            finally:
                await client.close()
        except OrchestratorError as exc:
            error = str(exc)
    elif row["kind"] == "postgres":
        try:
            await asyncio.to_thread(
                postgres.check, PostgresConfig.model_validate(row["config"]), secret
            )
        except SourceError as exc:
            error = str(exc)
    elif row["kind"] == "s3":
        try:
            await files(S3FilesConfig.model_validate(row["config"]), secret).check()
        except FileSourceError as exc:
            error = str(exc)
    async with db.tenant(tenant_id) as conn:
        await _set_health(conn, connector_id, error)
    return "error" if error else "ok"


async def poll_orchestrator(
    db: Database, secrets: SecretStore, tenant_id: UUID, connector_id: UUID,
    orchestrators: OrchestratorFactory | None = None, now: datetime | None = None,
) -> list[IngestResult]:  # fmt: skip
    """Lit les runs terminés des pipelines rattachés et les passe à la détection, comme le
    webhook. Lève OrchestratorError, après avoir noté l'état du connecteur."""
    row, secret = await _load(db, secrets, tenant_id, connector_id)
    orchestrator = ORCHESTRATOR_KINDS.get(row["kind"])
    if orchestrator is None:
        raise ConnectorError(f"pas un orchestrateur : {row['kind']}")
    if reason := await refused_target(row["kind"], row["config"]):
        async with db.tenant(tenant_id) as conn:
            await _set_health(conn, connector_id, reason)
        raise OrchestratorError(reason)
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "select external_id, name from app.pipelines "
            "where connector_id = %s and orchestrator = %s",
            (connector_id, orchestrator),
        )
        scrutinized = await cur.fetchall()
    now = now or datetime.now(UTC)
    since = (row["poll_cursor"] - POLL_OVERLAP) if row["poll_cursor"] else now - FIRST_POLL_WINDOW
    results: list[IngestResult] = []
    newest = row["poll_cursor"]
    try:
        client = (orchestrators or default_orchestrator_factory())(
            row["kind"], row["config"], secret
        )
        try:
            for pipeline in scrutinized:
                for run in await client.finished_runs(pipeline["external_id"], since):
                    event: dict[str, Any] = {
                        "pipeline": {
                            "external_id": pipeline["external_id"],
                            "name": pipeline["name"],
                            "orchestrator": orchestrator,
                        },
                        "run": {
                            "external_id": run.run_id,
                            "status": "succeeded" if run.state == "success" else "failed",
                            "started_at": run.start_date,
                            "finished_at": run.end_date,
                        },
                    }
                    if run.task_id:
                        event["run"]["task_id"] = run.task_id
                    if run.logs:
                        event["logs"] = run.logs
                    results.append(
                        await detection.ingest_run(
                            db, tenant_id, SYSTEM, RunEvent.model_validate(event)
                        )
                    )
                    if run.end_date and (newest is None or run.end_date > newest):
                        newest = run.end_date
        finally:
            await client.close()
    except OrchestratorError as exc:
        async with db.tenant(tenant_id) as conn:
            await _set_health(conn, connector_id, str(exc))
        raise
    async with db.tenant(tenant_id) as conn:
        await _set_health(conn, connector_id, None, newest)
    return results


async def connectors_to_poll(db: Database, kind: Kind, limit: int = 200) -> list[tuple[UUID, UUID]]:
    async with db.anonymous() as conn:
        cur = await conn.execute("select * from app.connectors_to_poll(%s, %s)", (kind, limit))
        return [(row["tenant_id"], row["connector_id"]) for row in await cur.fetchall()]


class RelaunchResult(BaseModel):
    outcome: Literal["relaunched", "no_connector", "not_applied"]
    run_id: str | None = None


async def relaunch_after_fix(
    db: Database, secrets: SecretStore, tenant_id: UUID, fix_id: UUID,
    airflow: AirflowFactory = default_airflow_factory,
    orchestrators: OrchestratorFactory | None = None,
) -> RelaunchResult:  # fmt: skip
    """Après fusion d'un correctif, relance le pipeline ; le run sert à la vérification."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            """
            select f.status, p.connector_id, p.external_id, p.orchestrator, c.kind
            from app.fixes f
            join app.incidents i on i.id = f.incident_id
            join app.pipelines p on p.id = i.pipeline_id
            left join app.connectors c on c.id = p.connector_id
            where f.id = %s
            """,
            (fix_id,),
        )
        fix = await cur.fetchone()
    if fix is None or fix["status"] != "applied":
        return RelaunchResult(outcome="not_applied")
    if fix["connector_id"] is None or fix["kind"] not in ORCHESTRATOR_KINDS:
        return RelaunchResult(outcome="no_connector")
    row, secret = await _load(db, secrets, tenant_id, fix["connector_id"])
    if reason := await refused_target(row["kind"], row["config"]):
        raise OrchestratorError(reason)
    client = (orchestrators or default_orchestrator_factory(airflow))(
        row["kind"], row["config"], secret
    )
    try:
        run_id = await client.trigger(fix["external_id"], {"autorepair_fix_id": str(fix_id)})
    finally:
        await client.close()
    async with db.tenant(tenant_id) as conn:
        await audit.record(conn, SYSTEM, "pipeline.relaunched", "fix", fix_id, {"run_id": run_id})
    return RelaunchResult(outcome="relaunched", run_id=run_id)


class ConnectorCreate(BaseModel):
    kind: Kind
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    config: dict[str, Any] = Field(default_factory=dict)
    secret: Annotated[str, StringConstraints(min_length=1, max_length=4000)] | None = None


class ConnectorUpdate(BaseModel):
    """Le type ne change pas ; sans secret, l'ancien est gardé (il n'est jamais réaffiché)."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    config: dict[str, Any] = Field(default_factory=dict)
    secret: Annotated[str, StringConstraints(min_length=1, max_length=4000)] | None = None


_DBT_RELATION = re.compile(
    r"\{\{\s*(?:ref|source)\s*\((?:\s*['\"][\w.-]+['\"]\s*,)?\s*['\"](?P<name>[\w.-]+)['\"]\s*\)\s*\}\}"
)


def relations_read_by(sql_text: str) -> list[str]:
    """Tables lues par un modèle : `ref`/`source` de dbt, sinon les tables du FROM."""
    names = [m["name"] for m in _DBT_RELATION.finditer(sql_text)]
    if names:
        return list(dict.fromkeys(names))
    from autorepair_core.fixes.sql import parse  # import local : le module SQL est lourd

    trees = parse(sql_text, "postgres") or []
    return list(
        dict.fromkeys(exp.table_name(t) for tree in trees for t in tree.find_all(exp.Table))
    )


async def fetch_sample(
    db: Database, secrets: SecretStore, tenant_id: UUID, pipeline_id: UUID, tables: list[str]
) -> dict[str, SampleTable]:
    """Échantillon lu dans la source rattachée au pipeline, ou vide s'il n'y en a pas."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "select c.id from app.pipelines p "
            "join app.connectors c on c.id = p.source_connector_id "
            "where p.id = %s and c.kind = 'postgres'",
            (pipeline_id,),
        )
        source = await cur.fetchone()
    if source is None or not tables:
        return {}
    row, secret = await _load(db, secrets, tenant_id, source["id"])
    if reason := await refused_target(row["kind"], row["config"]):
        async with db.tenant(tenant_id) as conn:
            await _set_health(conn, source["id"], reason)
        return {}
    try:
        sample = await asyncio.to_thread(
            postgres.sample_tables, PostgresConfig.model_validate(row["config"]), secret, tables
        )
    except SourceError as exc:
        async with db.tenant(tenant_id) as conn:
            await _set_health(conn, source["id"], str(exc))
        return {}
    async with db.tenant(tenant_id) as conn:
        await _set_health(conn, source["id"], None)
    return sample


async def fetch_files(
    db: Database, secrets: SecretStore, tenant_id: UUID, pipeline_id: UUID, text: str,
    files: FileSourceFactory = S3FileSource,
) -> dict[str, bytes]:  # fmt: skip
    """Premiers octets des fichiers cités par l'échec, lus dans la source de fichiers rattachée
    au pipeline ; vide s'il n'y en a pas ou si aucun fichier cité n'y figure."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "select c.id from app.pipelines p "
            "join app.connectors c on c.id = p.source_connector_id "
            "where p.id = %s and c.kind = 's3'",
            (pipeline_id,),
        )
        source = await cur.fetchone()
    if source is None:
        return {}
    row, secret = await _load(db, secrets, tenant_id, source["id"])
    if reason := await refused_target(row["kind"], row["config"]):
        async with db.tenant(tenant_id) as conn:
            await _set_health(conn, source["id"], reason)
        return {}
    config = S3FilesConfig.model_validate(row["config"])
    keys = file_references(text, config)
    if not keys:
        return {}
    try:
        found = await files(config, secret).read(keys)
    except FileSourceError as exc:
        async with db.tenant(tenant_id) as conn:
            await _set_health(conn, source["id"], str(exc))
        return {}
    async with db.tenant(tenant_id) as conn:
        await _set_health(conn, source["id"], None)
        if found:
            await audit.record(
                conn, SYSTEM, "connector.files_read", "connector", source["id"],
                {"pipeline_id": str(pipeline_id), "files": sorted(found)},
            )  # fmt: skip
    return found


async def attach_source(
    db: Database, tenant_id: UUID, actor: Actor, pipeline_id: UUID, connector_id: UUID | None
) -> None:
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            "update app.pipelines set source_connector_id = %s, updated_at = now() where id = %s",
            (connector_id, pipeline_id),
        )
        if cur.rowcount == 0:
            raise ConnectorNotFoundError(pipeline_id)
        await audit.record(
            conn,
            actor,
            "pipeline.source_changed",
            "pipeline",
            pipeline_id,
            {"connector_id": str(connector_id) if connector_id else None},
        )
