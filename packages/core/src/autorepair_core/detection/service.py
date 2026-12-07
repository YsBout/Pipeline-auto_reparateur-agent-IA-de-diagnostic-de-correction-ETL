"""Réception des runs et ouverture des incidents, avec dédoublonnage (F-05, F-08, F-09)."""

from uuid import UUID

from psycopg.types.json import Jsonb

from autorepair_core.db import Connection, Database, fetch_one
from autorepair_core.detection.extract import detection_signature, extract
from autorepair_core.detection.models import (
    MAX_LOGS_LENGTH,
    Incident,
    IngestResult,
    RunEvent,
    TimelineEvent,
)
from autorepair_core.pipelines import register_from_event
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor
from autorepair_core.validation import verify_after_run


async def ingest_run(db: Database, tenant_id: UUID, actor: Actor, event: RunEvent) -> IngestResult:
    async with db.tenant(tenant_id) as conn:
        pipeline = await register_from_event(
            conn,
            actor,
            event.pipeline.orchestrator,
            event.pipeline.external_id,
            event.pipeline.name or event.pipeline.external_id,
        )
        logs = event.logs
        truncated = logs is not None and len(logs) > MAX_LOGS_LENGTH
        if logs is not None and truncated:
            logs = logs[-MAX_LOGS_LENGTH:]

        cur = await conn.execute(
            """
            insert into app.runs
              (tenant_id, pipeline_id, external_run_id, status, task_id, started_at,
               finished_at, logs, logs_truncated, context)
            values (app.current_tenant_id(), %s, %s, %s, %s, %s, %s, %s, %s, %s)
            on conflict (tenant_id, pipeline_id, external_run_id) do nothing
            returning id
            """,
            (
                pipeline.id,
                event.run.external_id,
                event.run.status,
                event.run.task_id,
                event.run.started_at,
                event.run.finished_at,
                logs,
                truncated,
                Jsonb(event.context),
            ),
        )
        inserted = await cur.fetchone()
        if inserted is None:
            return await _existing_run(conn, pipeline.id, event.run.external_id)
        run_id: UUID = inserted["id"]

        if event.run.status != "failed":
            verified = await verify_after_run(
                conn, pipeline.id, succeeded=True, detection_signature=None
            )
            return IngestResult(
                run_id=run_id,
                pipeline_id=pipeline.id,
                incident_id=None,
                incident_created=False,
                duplicate_run=False,
                resolved_incidents=verified["resolved"],
            )

        if event.samples:
            async with conn.cursor() as samples_cur:
                await samples_cur.executemany(
                    "insert into app.run_samples (tenant_id, run_id, table_name, columns, rows) "
                    "values (app.current_tenant_id(), %s, %s, %s, %s)",
                    [
                        (run_id, name, Jsonb(table.columns), Jsonb(table.rows))
                        for name, table in event.samples.items()
                    ],
                )
        if event.files:
            async with conn.cursor() as files_cur:
                await files_cur.executemany(
                    "insert into app.run_files (tenant_id, run_id, name, content) "
                    "values (app.current_tenant_id(), %s, %s, %s)",
                    [(run_id, name, sample.content) for name, sample in event.files.items()],
                )

        error = extract(
            logs=logs,
            error_type=event.error.type if event.error else None,
            error_message=event.error.message if event.error else None,
            traceback=event.error.traceback if event.error else None,
            dataset=event.dataset,
        )
        signature = detection_signature(error, event.run.task_id)
        verified = await verify_after_run(
            conn, pipeline.id, succeeded=False, detection_signature=signature
        )
        cur = await conn.execute(
            """
            insert into app.incidents
              (tenant_id, pipeline_id, detection_signature, error_type, error_message,
               traceback, task_id, dataset)
            values (app.current_tenant_id(), %s, %s, %s, %s, %s, %s, %s)
            on conflict (tenant_id, pipeline_id, detection_signature)
              where status in ('open', 'diagnosed', 'awaiting_validation', 'verifying')
              do update set occurrences = app.incidents.occurrences + 1, updated_at = now()
            returning id, (xmax = 0) as created
            """,
            (
                pipeline.id,
                signature,
                error.error_type,
                error.message,
                error.traceback,
                event.run.task_id,
                error.dataset,
            ),
        )
        incident = await fetch_one(cur)
        await conn.execute(
            "update app.runs set incident_id = %s where id = %s", (incident["id"], run_id)
        )
        if incident["created"]:
            await audit.record(
                conn,
                actor,
                "incident.opened",
                "incident",
                incident["id"],
                {"pipeline_id": str(pipeline.id), "run_id": str(run_id)},
            )
    return IngestResult(
        run_id=run_id,
        pipeline_id=pipeline.id,
        incident_id=incident["id"],
        incident_created=incident["created"],
        duplicate_run=False,
        rollback_fixes=verified["rollbacks"],
    )


async def list_incidents(
    db: Database, tenant_id: UUID, user_id: UUID, *, limit: int = 50
) -> list[Incident]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select id, pipeline_id, status, error_type, error_message, traceback, task_id, "
            "dataset, category, occurrences, created_at, updated_at, escalated_at, "
            "escalation_reason, agent_error, agent_error_step, agent_error_at, agent_error_final, "
            "agent_paused_at "
            "from app.incidents order by created_at desc limit %s",
            (limit,),
        )
        return [Incident.model_validate(row) for row in await cur.fetchall()]


async def get_incident(conn: Connection, incident_id: UUID) -> Incident | None:
    cur = await conn.execute(
        "select id, pipeline_id, status, error_type, error_message, traceback, task_id, dataset, "
        "category, occurrences, created_at, updated_at, escalated_at, escalation_reason, "
        "agent_error, agent_error_step, agent_error_at, agent_error_final, agent_paused_at "
        "from app.incidents where id = %s",
        (incident_id,),
    )
    row = await cur.fetchone()
    return None if row is None else Incident.model_validate(row)


async def _existing_run(conn: Connection, pipeline_id: UUID, external_run_id: str) -> IngestResult:
    """Run déjà reçu (renvoi de l'orchestrateur) : on répond à l'identique, sans effet."""
    cur = await conn.execute(
        "select id, incident_id from app.runs where pipeline_id = %s and external_run_id = %s",
        (pipeline_id, external_run_id),
    )
    row = await fetch_one(cur)
    return IngestResult(
        run_id=row["id"],
        pipeline_id=pipeline_id,
        incident_id=row["incident_id"],
        incident_created=False,
        duplicate_run=True,
    )


class IncidentControlError(Exception):
    pass


# États où l'agent travaille encore : la pause et la relance n'ont de sens qu'ici.
AGENT_STATUSES = ("open", "diagnosed")


async def control_agent(
    db: Database, tenant_id: UUID, actor: Actor, incident_id: UUID, *, paused: bool
) -> Incident:
    """Met l'agent en pause sur cet incident, ou le relance : la relance lève la pause et
    efface la dernière panne notée ; l'appelant republie l'incident pour l'agent."""
    async with db.tenant(tenant_id, actor.id) as conn:
        incident = await get_incident(conn, incident_id)
        if incident is None:
            raise IncidentControlError("incident introuvable")
        if incident.status not in AGENT_STATUSES:
            raise IncidentControlError(
                "l'agent a fini son travail sur cet incident (en validation, en vérification "
                "ou clos) : rien à mettre en pause ni à relancer"
            )
        if paused:
            await conn.execute(
                "update app.incidents set agent_paused_at = coalesce(agent_paused_at, now()), "
                "updated_at = now() where id = %s",
                (incident_id,),
            )
        else:
            await conn.execute(
                "update app.incidents set agent_paused_at = null, agent_error = null, "
                "agent_error_step = null, agent_error_at = null, agent_error_final = false, "
                "updated_at = now() "
                "where id = %s",
                (incident_id,),
            )
        action = "incident.agent_paused" if paused else "incident.agent_relaunched"
        await audit.record(conn, actor, action, "incident", incident_id)
        updated = await get_incident(conn, incident_id)
    if updated is None:
        raise IncidentControlError("incident introuvable")
    return updated


# Correctif soumis (Pull Request ouverte) ou fusionné en attente du run de vérification :
# supprimer l'incident laisserait une Pull Request ou une vérification orpheline.
UNDELETABLE_STATUSES = ("awaiting_validation", "verifying")


async def delete_incident(db: Database, tenant_id: UUID, actor: Actor, incident_id: UUID) -> None:
    """Supprime un incident et ce qui en dépend (diagnostics, correctifs, rapports, décisions).
    Les runs et la mémoire d'incidents restent ; le journal d'audit garde la trace."""
    async with db.tenant(tenant_id, actor.id) as conn:
        incident = await get_incident(conn, incident_id)
        if incident is None:
            raise IncidentControlError("incident introuvable")
        if incident.status in UNDELETABLE_STATUSES:
            raise IncidentControlError(
                "un correctif de cet incident attend une décision ou sa vérification : "
                "approuvez-le ou rejetez-le d'abord"
            )
        cur = await conn.execute(
            "select count(*) as fixes, count(v.id) as decisions from app.fixes f "
            "left join app.validations v on v.fix_id = f.id where f.incident_id = %s",
            (incident_id,),
        )
        counts = await fetch_one(cur)
        await conn.execute("delete from app.incidents where id = %s", (incident_id,))
        await audit.record(
            conn,
            actor,
            "incident.deleted",
            "incident",
            incident_id,
            {
                "status": incident.status,
                "error_message": incident.error_message[:300],
                "fixes": counts["fixes"],
                "decisions": counts["decisions"],
            },
        )


MAX_BULK_DELETE = 200


async def delete_incidents(
    db: Database, tenant_id: UUID, actor: Actor, incident_ids: list[UUID]
) -> tuple[list[UUID], dict[UUID, str]]:
    """Suppression d'une sélection : chaque incident suit les règles de `delete_incident`.
    Renvoie les incidents supprimés et, pour les autres, la raison du refus."""
    deleted: list[UUID] = []
    refused: dict[UUID, str] = {}
    for incident_id in dict.fromkeys(incident_ids):
        try:
            await delete_incident(db, tenant_id, actor, incident_id)
        except IncidentControlError as exc:
            refused[incident_id] = str(exc)
        else:
            deleted.append(incident_id)
    return deleted, refused


async def find_incident(
    db: Database, tenant_id: UUID, user_id: UUID, incident_id: UUID
) -> Incident | None:
    async with db.tenant(tenant_id, user_id) as conn:
        return await get_incident(conn, incident_id)


# Détails repris du journal pour la chronologie : de quoi comprendre ce qui s'est passé, sans
# exposer à un lecteur des incidents le reste des données d'audit.
TIMELINE_KEYS = frozenset({
    "attempt", "attempts", "origin", "rule_id", "passed", "reason", "reasons", "risk",
    "confidence", "pr_url", "comment", "run_id", "category", "subcategory", "method",
    "decision", "channel", "error", "approvals", "required", "occurrences", "failed_checks",
    "runner", "without_pull_request", "login", "verdict", "remarks", "revised", "observations",
})  # fmt: skip


async def incident_timeline(
    db: Database, tenant_id: UUID, user_id: UUID, incident_id: UUID
) -> list[TimelineEvent] | None:
    """Ce qui est arrivé à l'incident et à ses correctifs, dans l'ordre ; None s'il n'existe
    pas. Lisible avec la lecture des incidents, sans le droit de lire tout le journal."""
    async with db.tenant(tenant_id, user_id) as conn:
        if await get_incident(conn, incident_id) is None:
            return None
        cur = await conn.execute(
            """
            select e.created_at as at, e.action, e.actor_type, e.object_type, e.object_id, e.data
            from app.audit_events e
            where (e.object_type = 'incident' and e.object_id = %s::text)
               or (e.object_type = 'fix' and e.object_id in (
                     select f.id::text from app.fixes f where f.incident_id = %s))
            order by e.seq
            limit 500
            """,
            (incident_id, incident_id),
        )
        rows = await cur.fetchall()
    return [
        TimelineEvent(
            at=row["at"],
            action=row["action"],
            actor_type=row["actor_type"],
            fix_id=UUID(row["object_id"]) if row["object_type"] == "fix" else None,
            data={k: v for k, v in (row["data"] or {}).items() if k in TIMELINE_KEYS},
        )
        for row in rows
    ]
