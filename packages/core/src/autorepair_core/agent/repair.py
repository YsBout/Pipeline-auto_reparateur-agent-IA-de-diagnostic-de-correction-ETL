"""Étapes 3 (chercher en mémoire) et 4 (corriger) de l'agent, appliquées à un incident."""

from typing import Any, Literal
from uuid import UUID

from psycopg import errors
from pydantic import BaseModel

from autorepair_core.agent import memory
from autorepair_core.agent.diagnosis import AGENT
from autorepair_core.db import Database
from autorepair_core.fixes import catalogue
from autorepair_core.fixes.models import FixContext, FixProposal, context_from_samples
from autorepair_core.fixes.repository import WorkspaceProvider
from autorepair_core.fixes.service import Fix, record_proposal
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.pipelines import AutonomyLevel, Pipeline, agent_is_active
from autorepair_core.sandbox.samples import incident_samples
from autorepair_core.tenancy import audit

FixOutcome = Literal[
    "proposed",
    "already_handled",
    "not_diagnosed",
    "agent_paused",
    "observation_only",
    "no_repository",
    "no_catalogue_fix",
]


class RecallResult(BaseModel):
    recollections: list[memory.Recollection]


class FixResult(BaseModel):
    outcome: FixOutcome
    fix: Fix | None = None


_INCIDENT_WITH_DIAGNOSIS = """
    select i.status, i.signature, i.category, d.id as diagnosis_id, d.subcategory,
           d.evidence, d.confidence::float as confidence,
           p.id as pipeline_id, p.name, p.orchestrator, p.external_id, p.repository,
           p.autonomy_level, p.agent_paused, p.created_at, p.updated_at
    from app.incidents i
    join app.pipelines p on p.id = i.pipeline_id
    left join lateral (
      select * from app.diagnoses d where d.incident_id = i.id order by d.created_at desc limit 1
    ) d on true
    where i.id = %s
"""


async def recall_step(db: Database, tenant_id: UUID, incident_id: UUID) -> RecallResult:
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(_INCIDENT_WITH_DIAGNOSIS, (incident_id,))
        row = await cur.fetchone()
        if row is None or row["signature"] is None:
            return RecallResult(recollections=[])
        found = await memory.recall(
            conn,
            signature=row["signature"],
            category=row["category"],
            subcategory=row["subcategory"],
        )
    return RecallResult(recollections=found)


async def fix_step(
    db: Database,
    tenant_id: UUID,
    incident_id: UUID,
    workspaces: WorkspaceProvider,
    context: FixContext | None = None,
) -> FixResult:
    """Propose un correctif du catalogue. Rejouable : un correctif existant n'est pas refait."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(_INCIDENT_WITH_DIAGNOSIS, (incident_id,))
        row = await cur.fetchone()
        if row is None or row["status"] != "diagnosed" or row["diagnosis_id"] is None:
            return FixResult(outcome="not_diagnosed")
        cur = await conn.execute(
            "select 1 from app.fixes where incident_id = %s limit 1", (incident_id,)
        )
        if await cur.fetchone() is not None:
            return FixResult(outcome="already_handled")
        if not await agent_is_active(conn, row["pipeline_id"]):
            return FixResult(outcome="agent_paused")
        if row["autonomy_level"] == AutonomyLevel.OBSERVATION:
            return FixResult(outcome="observation_only")
        pipeline = Pipeline.model_validate({**row, "id": row["pipeline_id"]})

    if context is None:
        async with db.tenant(tenant_id) as conn:
            context = context_from_samples(await incident_samples(conn, incident_id))

    # Lecture du dépôt hors transaction : elle peut prendre du temps.
    workspace = await workspaces.load(tenant_id, pipeline)
    if workspace is None:
        return FixResult(outcome="no_repository")
    problem = catalogue.Problem(
        category=row["category"],
        subcategory=row["subcategory"],
        evidence=row["evidence"],
        confidence=row["confidence"],
    )
    proposal = catalogue.propose(problem, workspace, context)

    try:
        return await _record(db, tenant_id, incident_id, row, proposal, workspace)
    except errors.UniqueViolation:
        # Une exécution concurrente du même incident a déjà enregistré son correctif.
        return FixResult(outcome="already_handled")


async def _record(
    db: Database,
    tenant_id: UUID,
    incident_id: UUID,
    row: dict[str, Any],
    proposal: FixProposal | None,
    workspace: Workspace,
) -> FixResult:
    async with db.tenant(tenant_id) as conn:
        if proposal is None:
            await audit.record(
                conn,
                AGENT,
                "fix.not_found",
                "incident",
                incident_id,
                {"category": row["category"], "subcategory": row["subcategory"]},
            )
            return FixResult(outcome="no_catalogue_fix")
        fix = await record_proposal(
            conn,
            incident_id=incident_id,
            diagnosis_id=row["diagnosis_id"],
            proposal=proposal,
            origin="rule",
            base_branch=workspace.branch,
            base_revision=workspace.revision,
        )
        await audit.record(
            conn,
            AGENT,
            "fix.proposed",
            "fix",
            fix.id,
            {
                "incident_id": str(incident_id),
                "rule_id": proposal.rule_id,
                "form": proposal.form,
                "confidence": proposal.confidence,
                "files": [c.path for c in proposal.changes],
            },
        )
    return FixResult(outcome="proposed", fix=fix)


async def stalled_incidents(
    db: Database, older_than_seconds: int, limit: int = 100
) -> list[tuple[UUID, UUID]]:
    async with db.anonymous() as conn:
        cur = await conn.execute(
            "select tenant_id, incident_id "
            "from app.stalled_incidents(make_interval(secs => %s), %s)",
            (older_than_seconds, limit),
        )
        return [(row["tenant_id"], row["incident_id"]) for row in await cur.fetchall()]
