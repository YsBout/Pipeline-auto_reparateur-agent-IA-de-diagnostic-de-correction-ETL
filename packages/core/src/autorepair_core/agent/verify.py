"""Étape 5 — Tester : le correctif proposé est exécuté en sandbox sur l'échantillon (F-18 à F-20).

Le rapport de preuve est conservé avec le correctif. Un correctif qui ne passe pas reste au
statut `test_failed` et n'est jamais soumis à validation.
"""

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from autorepair_core.agent.diagnosis import AGENT
from autorepair_core.db import Connection, Database, fetch_one
from autorepair_core.fixes.models import FixForm
from autorepair_core.pipelines import agent_is_active
from autorepair_core.sandbox.job import UnsupportedJobError, assertions_for, build_job
from autorepair_core.sandbox.runners import SandboxRunner
from autorepair_core.sandbox.samples import incident_files, incident_samples
from autorepair_core.tenancy import audit

TestOutcome = Literal[
    "passed", "failed", "unsupported", "no_fix", "already_handled", "agent_paused"
]


class TestReport(BaseModel):
    id: UUID
    fix_id: UUID
    runner: str
    image: str
    passed: bool
    checks: list[dict[str, Any]]
    inputs: dict[str, Any]
    outputs: dict[str, Any]
    metrics: dict[str, Any]
    error: str | None
    created_at: datetime


class TestResult(BaseModel):
    outcome: TestOutcome
    report: TestReport | None = None


async def test_step(
    db: Database, tenant_id: UUID, incident_id: UUID, runner: SandboxRunner
) -> TestResult:
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            """
            select f.id, f.status, f.form, f.changes, f.parameters, i.pipeline_id,
                   d.category, d.subcategory, d.evidence
            from app.fixes f
            join app.incidents i on i.id = f.incident_id
            left join app.diagnoses d on d.id = f.diagnosis_id
            where f.incident_id = %s
            order by f.attempt desc
            limit 1
            """,
            (incident_id,),
        )
        fix = await cur.fetchone()
        if fix is None:
            return TestResult(outcome="no_fix")
        if fix["status"] != "proposed":
            return TestResult(outcome="already_handled")
        if not await agent_is_active(conn, fix["pipeline_id"], incident_id):
            return TestResult(outcome="agent_paused")
        tables = await incident_samples(conn, incident_id)
        files = await incident_files(conn, incident_id)

    try:
        job = build_job(
            form=FixForm(fix["form"]),
            changes=fix["changes"],
            parameters=fix["parameters"],
            tables=tables,
            assertions=assertions_for(
                fix["category"], fix["subcategory"], fix["evidence"] or {}, fix["parameters"]
            ),
            files=files,
        )
    except UnsupportedJobError as exc:
        async with db.tenant(tenant_id) as conn:
            report = await _store(conn, fix["id"], runner, passed=False, error=str(exc))
            await audit.record(
                conn, AGENT, "fix.untestable", "fix", fix["id"], {"reason": str(exc)}
            )
        return TestResult(outcome="unsupported", report=report)

    # La sandbox peut durer : hors transaction. Une erreur d'infrastructure remonte et
    # Inngest relance l'étape.
    result = await runner.run(job)

    async with db.tenant(tenant_id) as conn:
        report = await _store(conn, fix["id"], runner, passed=bool(result["passed"]), result=result)
        await conn.execute(
            "update app.fixes set status = %s, updated_at = now() where id = %s",
            ("tested" if report.passed else "test_failed", fix["id"]),
        )
        await audit.record(
            conn,
            AGENT,
            "fix.tested",
            "fix",
            fix["id"],
            {
                "passed": report.passed,
                "runner": runner.name,
                "failed_checks": [c["name"] for c in report.checks if c["passed"] is False],
            },
        )
    return TestResult(outcome="passed" if report.passed else "failed", report=report)


async def latest_report(
    db: Database, tenant_id: UUID, user_id: UUID, fix_id: UUID
) -> TestReport | None:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select id, fix_id, runner, image, passed, checks, inputs, outputs, metrics, error, "
            "created_at from app.test_reports "
            "where fix_id = %s order by created_at desc limit 1",
            (fix_id,),
        )
        row = await cur.fetchone()
    return None if row is None else TestReport.model_validate(row)


async def _store(
    conn: Connection,
    fix_id: UUID,
    runner: SandboxRunner,
    *,
    passed: bool,
    result: dict[str, Any] | None = None,
    error: str | None = None,
) -> TestReport:
    result = result or {}
    cur = await conn.execute(
        """
        insert into app.test_reports
          (tenant_id, fix_id, runner, image, passed, checks, inputs, outputs, metrics, error)
        values (app.current_tenant_id(), %s, %s, %s, %s, %s, %s, %s, %s, %s)
        returning id, fix_id, runner, image, passed, checks, inputs, outputs, metrics, error,
          created_at
        """,
        (
            fix_id,
            runner.name,
            runner.image,
            passed,
            Jsonb(result.get("checks", [])),
            Jsonb(result.get("inputs", {})),
            Jsonb(result.get("outputs", {})),
            Jsonb(result.get("metrics", {})),
            error,
        ),
    )
    return TestReport.model_validate(await fetch_one(cur))
