"""Enregistrement et lecture des correctifs proposés."""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from autorepair_core.db import Connection, Database, fetch_one
from autorepair_core.fixes.models import FixForm, FixProposal

Origin = Literal["rule", "memory", "llm"]


class Fix(BaseModel):
    id: UUID
    incident_id: UUID
    attempt: int
    origin: Origin
    rule_id: str | None
    form: FixForm
    summary: str
    diff: str
    confidence: float
    notes: list[str]
    parameters: dict[str, Any]
    status: str
    risk: dict[str, Any] | None
    branch: str | None
    pr_number: int | None
    pr_url: str | None
    revert_pr_url: str | None
    # Soumis sans Pull Request : politique du tenant, dossier local ou pas de connexion GitHub.
    pr_skipped_reason: str | None = None
    # Dernier avis humain sur le correctif décidé (F-30).
    feedback: Literal["good", "bad"] | None = None
    created_at: datetime


async def record_proposal(
    conn: Connection,
    *,
    incident_id: UUID,
    diagnosis_id: UUID | None,
    proposal: FixProposal,
    origin: Origin,
    attempt: int = 1,
    base_branch: str | None = None,
    base_revision: str | None = None,
    impact: dict[str, Any] | None = None,
) -> Fix:
    cur = await conn.execute(
        """
        insert into app.fixes
          (tenant_id, incident_id, diagnosis_id, attempt, origin, rule_id, form, summary, diff,
           changes, confidence, notes, parameters, base_branch, base_revision, impact)
        values (app.current_tenant_id(), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                %s)
        returning id, incident_id, attempt, origin, rule_id, form, summary, diff, confidence::float,
          notes, parameters, status, risk, branch, pr_number, pr_url, revert_pr_url, created_at
        """,
        (
            incident_id,
            diagnosis_id,
            attempt,
            origin,
            proposal.rule_id,
            proposal.form,
            proposal.summary,
            proposal.diff,
            Jsonb(
                [{"path": c.path, "before": c.before, "after": c.after} for c in proposal.changes]
            ),
            proposal.confidence,
            list(proposal.notes),
            Jsonb(proposal.parameters),
            base_branch,
            base_revision,
            None if impact is None else Jsonb(impact),
        ),
    )
    return Fix.model_validate(await fetch_one(cur))


async def list_fixes(db: Database, tenant_id: UUID, user_id: UUID, incident_id: UUID) -> list[Fix]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select id, incident_id, attempt, origin, rule_id, form, summary, diff, "
            "confidence::float, notes, parameters, status, risk, branch, pr_number, pr_url, "
            "revert_pr_url, pr_skipped_reason, created_at, "
            "(select x.verdict from app.fix_feedback x "
            "where x.fix_id = app.fixes.id order by x.created_at desc limit 1) as feedback "
            "from app.fixes where incident_id = %s order by attempt",
            (incident_id,),
        )
        return [Fix.model_validate(row) for row in await cur.fetchall()]
