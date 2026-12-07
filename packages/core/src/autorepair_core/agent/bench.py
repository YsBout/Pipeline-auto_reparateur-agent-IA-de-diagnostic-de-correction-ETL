"""Banc d'injection de pannes du client (F-36), lancé sur ses propres pipelines de test.

Le banc lit les modèles dbt du dépôt du pipeline et un échantillon des tables qu'ils lisent,
dans la source du pipeline. Il injecte des pannes dans une COPIE de l'échantillon (jamais dans
la source) : colonne renommée, valeurs nulles, format de date, format de nombre. Chaque panne
suit le vrai parcours de l'agent (extraction, qualification, catalogue), puis la sandbox
exécute le correctif sur les données en panne et compare sa sortie à celle du modèle sain sur
les données saines. Le SQL du client ne s'exécute que dans la sandbox.
"""

import random
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from autorepair_core.agent.qualify import qualify
from autorepair_core.connectors.service import relations_read_by
from autorepair_core.db import Database, fetch_one
from autorepair_core.detection.extract import extract
from autorepair_core.fixes import catalogue
from autorepair_core.fixes.models import context_from_samples
from autorepair_core.fixes.repository import WorkspaceProvider
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.pipelines import Pipeline
from autorepair_core.sandbox.job import (
    SampleTable,
    UnsupportedJobError,
    assertions_for,
    build_job,
    render_dbt,
    to_duckdb,
)
from autorepair_core.sandbox.runners import SandboxError, SandboxRunner
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

Outcome = Literal["repaired", "false_correction", "rejected_by_sandbox", "escalated"]
Sampler = Callable[[list[str]], Awaitable[dict[str, SampleTable]]]
MAX_MODELS = 5
MAX_SCENARIOS = 20
NULLED_ROWS = 3


@dataclass
class Scenario:
    id: str
    category: str
    model: str
    logs: str
    tables: dict[str, SampleTable]
    # Données saines attendues en sortie (la panne retirée, par exemple sans les lignes nulles).
    reference: dict[str, SampleTable]


class ScenarioResult(BaseModel):
    id: str
    category: str
    model: str
    diagnosis: str
    outcome: Outcome
    rule_id: str | None
    detail: str


class BenchSummary(BaseModel):
    count: int
    repair_rate: float
    false_correction_rate: float
    rejected_by_sandbox_rate: float
    escalation_rate: float
    results: list[ScenarioResult]
    # Modèles écartés faute d'échantillon, et pourquoi.
    skipped: list[str]


def _dbt_error(model_path: str, lines: list[str]) -> str:
    name = model_path.rsplit("/", 1)[-1].removesuffix(".sql")
    return "\n".join([f"12:00:02  Database Error in model {name} ({model_path})", *lines])


def _mentions(sql: str, column: str) -> bool:
    return re.search(rf"(?<![\w.]){re.escape(column)}(?!\w)", sql, re.IGNORECASE) is not None


def _casts(sql: str, column: str, types: str) -> bool:
    col = re.escape(column)
    patterns = [
        rf"{col}\s*::\s*(?:{types})",
        rf"cast\s*\(\s*{col}\s+as\s+(?:{types})",
        rf"to_date\s*\(\s*{col}" if "date" in types else r"(?!x)x",
        rf"to_number\s*\(\s*{col}" if "numeric" in types else r"(?!x)x",
    ]
    return any(re.search(p, sql, re.IGNORECASE) for p in patterns)


def _copy(tables: dict[str, SampleTable]) -> dict[str, SampleTable]:
    return {
        n: SampleTable(columns=list(t.columns), rows=[list(r) for r in t.rows])
        for n, t in tables.items()
    }


def _iso_dates(values: list[Any]) -> bool:
    texts = [v for v in values if v is not None]
    if not texts or not all(isinstance(v, str) for v in texts):
        return False
    try:
        for value in texts:
            date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _numbers(values: list[Any]) -> bool:
    present = [v for v in values if v is not None]
    return bool(present) and all(
        isinstance(v, int | float) and not isinstance(v, bool) for v in present
    )


def scenarios_for(
    model_path: str, sql: str, tables: dict[str, SampleTable], seed: int = 2026
) -> list[Scenario]:
    """Pannes applicables à ce modèle et à son échantillon, de façon déterministe."""
    rng = random.Random(f"{seed}:{model_path}")  # noqa: S311 (tirage reproductible, pas un secret)
    found: list[Scenario] = []
    for table_name, table in tables.items():
        if not table.rows:
            continue
        for index, column in enumerate(table.columns):
            if not _mentions(sql, column):
                continue
            values = [row[index] for row in table.rows]
            key = f"{model_path}:{table_name}.{column}"

            # Colonne renommée dans la source, avec puis sans l'indice de PostgreSQL.
            renamed = f"{column}_v2"
            for level, hint in ((1, True), (2, False)):
                faulty = _copy(tables)
                faulty[table_name].columns[index] = renamed
                lines = [f'  column "{column}" does not exist']
                if hint:
                    lines.append(
                        "  HINT:  Perhaps you meant to reference the column "
                        f'"{table_name}.{renamed}".'
                    )
                found.append(
                    Scenario(
                        f"schema-{level}:{key}",
                        "schema",
                        model_path,
                        _dbt_error(model_path, lines),
                        faulty,
                        _copy(tables),
                    )
                )

            # Valeurs nulles dans une colonne que la cible déclare non nulle : les lignes
            # nulles doivent être écartées, pas inventées.
            if len(table.rows) > NULLED_ROWS:
                faulty = _copy(tables)
                hit = set(rng.sample(range(len(table.rows)), NULLED_ROWS))
                for i in hit:
                    faulty[table_name].rows[i][index] = None
                reference = _copy(tables)
                reference[table_name].rows = [
                    r for i, r in enumerate(reference[table_name].rows) if i not in hit
                ]
                model = model_path.rsplit("/", 1)[-1].removesuffix(".sql")
                lines = [
                    f'  null value in column "{column}" of relation "{model}" '
                    "violates not-null constraint"
                ]
                found.append(
                    Scenario(
                        f"values-null:{key}",
                        "values",
                        model_path,
                        _dbt_error(model_path, lines),
                        faulty,
                        reference,
                    )
                )

            # Dates passées au format jour/mois/année, là où le modèle les convertit.
            if _iso_dates(values) and _casts(sql, column, "date|timestamp"):
                faulty = _copy(tables)
                for row in faulty[table_name].rows:
                    if row[index] is not None:
                        row[index] = date.fromisoformat(row[index]).strftime("%d/%m/%Y")
                first = next(
                    (
                        r[index]
                        for r in faulty[table_name].rows
                        if r[index] and int(r[index][:2]) > 12
                    ),
                    next(r[index] for r in faulty[table_name].rows if r[index]),
                )
                found.append(
                    Scenario(
                        f"date:{key}",
                        "date_format",
                        model_path,
                        _dbt_error(
                            model_path, [f'  invalid input syntax for type date: "{first}"']
                        ),
                        faulty,
                        _copy(tables),
                    )
                )

            # Nombres à virgule décimale, là où le modèle les convertit.
            if _numbers(values) and _casts(sql, column, "numeric|decimal|float|double precision"):
                faulty = _copy(tables)
                for row in faulty[table_name].rows:
                    if row[index] is not None:
                        row[index] = f"{float(row[index]):.2f}".replace(".", ",")
                first = next(r[index] for r in faulty[table_name].rows if r[index] is not None)
                found.append(
                    Scenario(
                        f"number:{key}",
                        "number_format",
                        model_path,
                        _dbt_error(
                            model_path, [f'  invalid input syntax for type numeric: "{first}"']
                        ),
                        faulty,
                        _copy(tables),
                    )
                )
    return found


async def run_scenario(
    scenario: Scenario, workspace: Workspace, sandbox: SandboxRunner
) -> ScenarioResult:
    error = extract(logs=scenario.logs)
    q = qualify(
        error_type=error.error_type, message=error.message, traceback=error.traceback,
        logs=scenario.logs, dataset=error.dataset,
    )  # fmt: skip

    def result(outcome: Outcome, rule_id: str | None, detail: str) -> ScenarioResult:
        return ScenarioResult(
            id=scenario.id, category=scenario.category, model=scenario.model,
            diagnosis=f"{q.category}/{q.subcategory}", outcome=outcome, rule_id=rule_id,
            detail=detail,
        )  # fmt: skip

    problem = catalogue.Problem(q.category, q.subcategory, q.evidence, q.confidence)
    proposal = catalogue.propose(problem, workspace, context_from_samples(scenario.tables))
    if proposal is None:
        return result("escalated", None, "aucun correctif du catalogue")
    changes = [{"path": c.path, "before": c.before, "after": c.after} for c in proposal.changes]
    try:
        job = build_job(
            form=proposal.form, changes=changes, parameters=proposal.parameters,
            tables=scenario.tables,
            assertions=assertions_for(q.category, q.subcategory, q.evidence, proposal.parameters),
        )  # fmt: skip
    except UnsupportedJobError as exc:
        return result("escalated", proposal.rule_id, f"non testable : {exc}")
    original = workspace.read(scenario.model)
    job["reference"] = {
        "tables": {n: t.model_dump() for n, t in scenario.reference.items()},
        "sql": to_duckdb(original, "postgres"),
    }
    try:
        report = await sandbox.run(job)
    except SandboxError as exc:
        return result("escalated", proposal.rule_id, f"sandbox indisponible : {exc}")
    if not report.get("passed"):
        failed = [c["name"] for c in report.get("checks", []) if c.get("passed") is False]
        return result("rejected_by_sandbox", proposal.rule_id, f"contrôles en échec : {failed}")
    if (report.get("bench") or {}).get("matches_expected"):
        return result("repaired", proposal.rule_id, "sortie conforme à celle du modèle sain")
    return result("false_correction", proposal.rule_id, "tests passés mais sortie différente")


def summarize(results: list[ScenarioResult], skipped: list[str]) -> BenchSummary:
    def rate(outcome: Outcome) -> float:
        return (
            round(sum(r.outcome == outcome for r in results) / len(results), 4) if results else 0.0
        )

    return BenchSummary(
        count=len(results),
        repair_rate=rate("repaired"),
        false_correction_rate=rate("false_correction"),
        rejected_by_sandbox_rate=rate("rejected_by_sandbox"),
        escalation_rate=rate("escalated"),
        results=results,
        skipped=skipped,
    )


async def run_bench(
    workspace: Workspace, sampler: Sampler, sandbox: SandboxRunner, limit: int = MAX_SCENARIOS
) -> BenchSummary:
    """Banc complet sur les modèles du dépôt, dans la limite de `limit` pannes."""
    models = [p for p in workspace.paths(".sql") if p.startswith("models/")][:MAX_MODELS]
    scenarios: list[Scenario] = []
    skipped: list[str] = []
    for path in models:
        sql = workspace.read(path)
        relations = relations_read_by(sql)
        tables = await sampler(relations) if relations else {}
        if not tables:
            skipped.append(f"{path} : aucun échantillon lisible dans la source")
            continue
        try:
            render_dbt(sql)
        except UnsupportedJobError as exc:
            skipped.append(f"{path} : {exc}")
            continue
        scenarios += scenarios_for(path, sql, tables)
    results = [await run_scenario(s, workspace, sandbox) for s in scenarios[:limit]]
    return summarize(results, skipped)


class BenchRunRecord(BaseModel):
    id: UUID
    pipeline_id: UUID
    status: Literal["queued", "running", "done", "failed"]
    summary: BenchSummary | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None


class BenchBusyError(Exception):
    """Un banc est déjà en cours sur ce pipeline."""


async def request_run(
    db: Database, tenant_id: UUID, actor: Actor, pipeline_id: UUID
) -> BenchRunRecord:
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            "select 1 from app.bench_runs where pipeline_id = %s "
            "and status in ('queued', 'running') and created_at > now() - interval '1 hour'",
            (pipeline_id,),
        )
        if await cur.fetchone() is not None:
            raise BenchBusyError(pipeline_id)
        cur = await conn.execute(
            """
            insert into app.bench_runs (tenant_id, pipeline_id, requested_by)
            values (app.current_tenant_id(), %s, %s)
            returning id, pipeline_id, status, summary, error, created_at, finished_at
            """,
            (pipeline_id, actor.id),
        )
        run = BenchRunRecord.model_validate(await fetch_one(cur))
        await audit.record(
            conn, actor, "bench.requested", "pipeline", pipeline_id, {"run": str(run.id)}
        )
    return run


async def list_runs(
    db: Database, tenant_id: UUID, user_id: UUID, pipeline_id: UUID | None = None, limit: int = 20
) -> list[BenchRunRecord]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select id, pipeline_id, status, summary, error, created_at, finished_at "
            "from app.bench_runs where (%s::uuid is null or pipeline_id = %s) "
            "order by created_at desc limit %s",
            (pipeline_id, pipeline_id, limit),
        )
        return [BenchRunRecord.model_validate(r) for r in await cur.fetchall()]


async def execute_run(
    db: Database,
    tenant_id: UUID,
    run_id: UUID,
    workspaces: WorkspaceProvider,
    sampler: Callable[[UUID, list[str]], Awaitable[dict[str, SampleTable]]],
    sandbox: SandboxRunner,
) -> BenchRunRecord | None:
    """Exécute un banc demandé ; l'état final et les résultats sont enregistrés."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "update app.bench_runs set status = 'running' where id = %s and status = 'queued' "
            "returning pipeline_id",
            (run_id,),
        )
        row = await cur.fetchone()
        if row is None:
            return None
        cur = await conn.execute(
            "select id, name, orchestrator, external_id, repository, git_provider, "
            "autonomy_level, agent_paused, connector_id, source_connector_id, agent_profile_id, "
            "created_at, "
            "updated_at from app.pipelines where id = %s",
            (row["pipeline_id"],),
        )
        pipeline = Pipeline.model_validate(await fetch_one(cur))
    summary: BenchSummary | None = None
    error: str | None = None
    try:
        workspace = await workspaces.load(tenant_id, pipeline)
        if workspace is None:
            error = (
                f"dépôt du pipeline introuvable : « {pipeline.repository or ''} » "
                "(organisation/dépôt sur GitHub, ou dossier local en développement)"
            )
        else:
            summary = await run_bench(
                workspace, lambda relations: sampler(pipeline.id, relations), sandbox
            )
            if summary.count == 0:
                error = "aucune panne applicable : " + (
                    "; ".join(summary.skipped)
                    or "aucune colonne de l'échantillon lue par les modèles"
                )
    except Exception as exc:  # banc d'essai : l'erreur est rapportée au client, pas relancée
        error = f"{type(exc).__name__} : {str(exc)[:300]}"
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            """
            update app.bench_runs set status = %s, summary = %s, error = %s, finished_at = now()
            where id = %s
            returning id, pipeline_id, status, summary, error, created_at, finished_at
            """,
            (
                "failed" if summary is None else "done",
                Jsonb(summary.model_dump()) if summary else None,
                error,
                run_id,
            ),
        )
        record = BenchRunRecord.model_validate(await fetch_one(cur))
        await audit.record(
            conn, Actor(type="system"), "bench.finished", "pipeline", pipeline.id,
            {"run": str(run_id), "status": record.status,
             "repair_rate": summary.repair_rate if summary else None},
        )  # fmt: skip
    return record
