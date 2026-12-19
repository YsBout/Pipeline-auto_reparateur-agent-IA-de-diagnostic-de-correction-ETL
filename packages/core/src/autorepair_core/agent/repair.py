"""Étapes 3 (chercher en mémoire) et 4 (corriger) de l'agent, appliquées à un incident."""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from typing import Any, Literal
from uuid import UUID

from psycopg import errors
from pydantic import BaseModel

from autorepair_core.agent import memory
from autorepair_core.agent.assist import llm_fix
from autorepair_core.agent.budget import incident_budget
from autorepair_core.agent.category_fixers import category_fixer
from autorepair_core.agent.diagnosis import AGENT
from autorepair_core.agent.review import review_fix
from autorepair_core.agent_profiles import agent_profile_of, policy_for_pipeline
from autorepair_core.connectors.service import relations_read_by
from autorepair_core.db import Connection, Database
from autorepair_core.fixes import catalogue, lineage
from autorepair_core.fixes.models import FixContext, FixForm, FixProposal, context_from_samples
from autorepair_core.fixes.repository import WorkspaceProvider, why_missing
from autorepair_core.fixes.service import Fix, Origin, record_proposal
from autorepair_core.fixes.workspace import FileChange, Workspace
from autorepair_core.llm.gateway import Gateway
from autorepair_core.pipelines import AutonomyLevel, Pipeline, agent_is_active
from autorepair_core.sandbox.job import SampleTable
from autorepair_core.sandbox.samples import (
    incident_files,
    incident_samples,
    store_incident_files,
    store_incident_samples,
)
from autorepair_core.tenancy import audit
from autorepair_core.validation import rule_track_record

FixOutcome = Literal[
    "proposed",
    "already_handled",
    "not_diagnosed",
    "agent_paused",
    "observation_only",
    "no_repository",
    "no_catalogue_fix",
    "no_llm",
    "no_llm_fix",
    # Plafond de jetons ou durée maximale de l'incident atteint : un humain reprend la main.
    "budget_exhausted",
]
EscalationReason = Literal["attempts", "tokens", "duration"]

MAX_ATTEMPTS = 3

# Lecture d'un échantillon dans la source du pipeline : (pipeline, tables) -> échantillon.
Sampler = Callable[[UUID, list[str]], Awaitable[dict[str, SampleTable]]]
# Pipeline et texte de l'erreur -> fichiers cités, lus dans la source de fichiers (F-07).
FileReader = Callable[[UUID, str], Awaitable[dict[str, bytes]]]


class RecallResult(BaseModel):
    recollections: list[memory.Recollection]


class FixResult(BaseModel):
    outcome: FixOutcome
    fix: Fix | None = None
    # Ce qui empêche d'avancer, en termes que l'on peut corriger (dépôt illisible, par exemple).
    detail: str | None = None


_INCIDENT_WITH_DIAGNOSIS = """
    select i.status, i.signature, i.category, d.id as diagnosis_id, d.subcategory,
           d.evidence, d.confidence::float as confidence, d.cause, i.error_type,
           i.error_message, i.traceback,
           p.id as pipeline_id, p.name, p.orchestrator, p.external_id, p.repository,
           p.git_provider,
           p.autonomy_level, p.agent_paused, p.created_at, p.updated_at
    from app.incidents i
    join app.pipelines p on p.id = i.pipeline_id
    left join lateral (
      select * from app.diagnoses d where d.incident_id = i.id order by d.created_at desc limit 1
    ) d on true
    where i.id = %s
"""


async def recall_step(
    db: Database, tenant_id: UUID, incident_id: UUID, gateway: Gateway | None = None
) -> RecallResult:
    """Souvenirs semblables. Avec un profil « embeddings », la panne est aussi comparée par
    similarité (vecteur calculé hors transaction) ; sans lui, la recherche reste déterministe."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(_INCIDENT_WITH_DIAGNOSIS, (incident_id,))
        row = await cur.fetchone()
    if row is None or row["signature"] is None:
        return RecallResult(recollections=[])
    vector = None
    if gateway is not None:
        summary = memory.summarize(row["error_message"], row["cause"])
        vector = await gateway.embed(
            tenant_id,
            lambda level: [
                memory.embedding_text(level, row["category"], row["subcategory"], summary)
            ],
            incident_id=incident_id,
        )
    async with db.tenant(tenant_id) as conn:
        found = await memory.recall(
            conn,
            signature=row["signature"],
            category=row["category"],
            subcategory=row["subcategory"],
            embedding=vector.vectors[0] if vector else None,
            embedding_model=vector.model if vector else None,
        )
    return RecallResult(recollections=found)


async def fix_step(
    db: Database,
    tenant_id: UUID,
    incident_id: UUID,
    workspaces: WorkspaceProvider,
    context: FixContext | None = None,
    *,
    gateway: Gateway | None = None,
    attempt: int = 1,
    sampler: Sampler | None = None,
    file_reader: FileReader | None = None,
) -> FixResult:
    """Propose un correctif. Moteur « graphe d'états » (défaut) : catalogue et mémoire d'abord,
    LLM sinon. Moteur « LLM » : le modèle d'abord, catalogue et mémoire en repli. Les tentatives
    2 et 3 reprennent l'échec de la précédente en sandbox (chapitre 4). Rejouable sans effet."""
    if not 1 <= attempt <= MAX_ATTEMPTS:
        raise ValueError("trois tentatives au plus")
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(_INCIDENT_WITH_DIAGNOSIS, (incident_id,))
        row = await cur.fetchone()
        if row is None or row["status"] != "diagnosed" or row["diagnosis_id"] is None:
            return FixResult(outcome="not_diagnosed")
        cur = await conn.execute(
            "select attempt, status, summary, id from app.fixes where incident_id = %s "
            "order by attempt desc limit 1",
            (incident_id,),
        )
        previous = await cur.fetchone()
        expected_previous = attempt - 1
        if (previous["attempt"] if previous else 0) != expected_previous:
            return FixResult(outcome="already_handled")
        if previous is not None and previous["status"] != "test_failed":
            return FixResult(outcome="already_handled")
        if not await agent_is_active(conn, row["pipeline_id"], incident_id):
            return FixResult(outcome="agent_paused")
        if row["autonomy_level"] == AutonomyLevel.OBSERVATION:
            return FixResult(outcome="observation_only")
        if (await incident_budget(conn, incident_id)).exhausted:
            return FixResult(outcome="budget_exhausted")
        pipeline = Pipeline.model_validate({**row, "id": row["pipeline_id"]})
        tables = await incident_samples(conn, incident_id)
        files = await incident_files(conn, incident_id)
        policy = await policy_for_pipeline(conn, row["pipeline_id"])
        agent_profile = await agent_profile_of(conn, row["pipeline_id"])
        feedback = await _feedback(conn, previous["id"], previous["summary"]) if previous else None
    # Lecture du dépôt hors transaction : elle peut prendre du temps.
    workspace = await workspaces.load(tenant_id, pipeline)
    if workspace is None:
        return FixResult(
            outcome="no_repository", detail=await why_missing(workspaces, tenant_id, pipeline)
        )
    if not tables and sampler is not None:
        # Pas d'échantillon reçu : lecture des tables du modèle dans la source (F-07).
        model = workspace.find_model(row["evidence"].get("dataset") or row["evidence"].get("table"))
        if model is not None:
            tables = await sampler(pipeline.id, relations_read_by(workspace.read(model)))
            if tables:
                async with db.tenant(tenant_id) as conn:
                    await store_incident_samples(conn, incident_id, tables)
    if not files and file_reader is not None:
        # Pas de fichier reçu : lecture des fichiers cités par l'échec dans la source (F-07).
        async with db.tenant(tenant_id) as conn:
            cur = await conn.execute(
                "select logs from app.runs where incident_id = %s "
                "order by received_at desc limit 1",
                (incident_id,),
            )
            run = await cur.fetchone()
        text = "\n".join(
            filter(None, [row["error_message"], row["traceback"], run["logs"] if run else None])
        )
        files = await file_reader(pipeline.id, text)
        if files:
            async with db.tenant(tenant_id) as conn:
                await store_incident_files(conn, incident_id, files)
    if context is None:
        context = context_from_samples(tables, files=files)
    problem = catalogue.Problem(
        category=row["category"],
        subcategory=row["subcategory"],
        evidence=row["evidence"],
        confidence=row["confidence"],
    )

    # Modèles du profil d'agent du pipeline d'abord, ceux du tenant en repli.
    if gateway is not None:
        gateway = gateway.for_agent_profile(agent_profile)

    # Pourquoi le modèle n'a rien donné : affiché sur l'incident avec la panne de l'agent.
    llm_trace: list[str] = []

    error = {k: row[k] for k in ("error_type", "error_message", "traceback")}

    async def generate(llm: Gateway, remarks: Sequence[str] = ()) -> FixProposal | None:
        return await llm_fix(
            llm,
            tenant_id,
            incident_id,
            problem=problem,
            cause=row["cause"] or "",
            error=error,
            workspace=workspace,
            tables=tables,
            feedback=[*(feedback or []), *(f"Relecteur : {r}" for r in remarks)] or None,
            sensitive_columns=policy.sensitive_columns,
            trace=llm_trace,
            # Correcteur de la catégorie de la panne, si activé ; sinon le correcteur général.
            specialist=category_fixer(policy, problem.category),
        )

    async def ask_llm(llm: Gateway) -> FixProposal | None:
        proposal = await generate(llm)
        if proposal is None:
            return None
        # Agent relecteur (désactivé par défaut) : une reprise au plus, avec ses remarques. Si la
        # reprise échoue, le premier correctif poursuit : la sandbox reste le juge.
        review = await review_fix(
            llm, policy, tenant_id, incident_id,
            problem=problem, cause=row["cause"] or "", error=error, proposal=proposal,
            sensitive_columns=policy.sensitive_columns, trace=llm_trace,
        )  # fmt: skip
        if review is None:
            return proposal
        revised = None if review.approved else await generate(llm, review.remarks)
        async with db.tenant(tenant_id) as conn:
            await audit.record(
                conn, AGENT, "fix.reviewed", "incident", incident_id,
                {
                    "attempt": attempt,
                    "verdict": "approve" if review.approved else "revise",
                    "remarks": list(review.remarks),
                    "revised": revised is not None,
                },
            )  # fmt: skip
        return revised or proposal

    proposal: FixProposal | None = None
    # Moteur « LLM » : le modèle propose d'abord ; sans profil LLM, le graphe d'états s'applique.
    llm_first = policy.agent_engine == "llm"
    if llm_first and gateway is not None:
        proposal = await ask_llm(gateway)
    # Le catalogue est déterministe : le rejouer après un échec redonnerait le même correctif.
    if proposal is None and attempt == 1:
        proposal = catalogue.propose(problem, workspace, context)
    if proposal is None and attempt == 1 and policy.reuse_min_similarity is not None:
        # Puis un correctif déjà validé pour une panne semblable (F-29), avant tout LLM.
        found = await recall_step(db, tenant_id, incident_id, gateway)
        proposal = await _reuse(
            db, tenant_id, found.recollections, workspace, policy.reuse_min_similarity
        )
    if proposal is not None and proposal.rule_id:
        async with db.tenant(tenant_id) as conn:
            proposal = await _weigh_by_track_record(conn, proposal, proposal.rule_id)
    if proposal is None and attempt > 1:
        if gateway is None:
            return FixResult(outcome="no_llm", detail=NO_GATEWAY)
        if llm_first:
            return FixResult(outcome="no_llm_fix", detail=_llm_detail(llm_trace))
    if proposal is None and gateway is not None and not llm_first:
        proposal = await ask_llm(gateway)
        if proposal is None and attempt > 1:
            return FixResult(outcome="no_llm_fix", detail=_llm_detail(llm_trace))

    try:
        result = await _record(db, tenant_id, incident_id, row, proposal, workspace, attempt)
    except errors.UniqueViolation:
        # Une exécution concurrente du même incident a déjà enregistré son correctif.
        return FixResult(outcome="already_handled")
    if result.outcome == "no_catalogue_fix":
        result.detail = NO_GATEWAY if gateway is None else _llm_detail(llm_trace)
    return result


# Sans coffre de secrets, le worker ne peut lire aucune clé ni aucun profil LLM.
NO_GATEWAY = (
    "LLM non appelé : le worker tourne sans coffre de secrets (SECRETS_MASTER_KEY ou KMS absent)"
)


def _llm_detail(trace: list[str]) -> str | None:
    return f"LLM : {' ; '.join(trace)}" if trace else None


async def _feedback(conn: Connection, fix_id: UUID, summary: str) -> list[str]:
    """Ce que la tentative précédente a appris : le correctif essayé et les contrôles échoués."""
    cur = await conn.execute(
        "select checks, error from app.test_reports where fix_id = %s "
        "order by created_at desc limit 1",
        (fix_id,),
    )
    report = await cur.fetchone()
    lines = [f"Correctif essayé : {summary}"]
    if report is not None:
        lines += [f"{c['name']} : {c['detail']}" for c in report["checks"] if c["passed"] is False]
        if report["error"]:
            lines.append(report["error"])
    return lines


# En dessous, une règle n'a pas assez servi dans le tenant pour que ses désaveux comptent.
MIN_TRACK_RECORD = 2
DISOWNED_RULE_FACTOR = 0.8


async def _weigh_by_track_record(
    conn: Connection, proposal: FixProposal, rule_id: str
) -> FixProposal:
    """Retour humain réinjecté (F-30) : une règle plus souvent désavouée (rejet, retour
    arrière, avis négatif) qu'approuvée dans ce tenant voit sa confiance baisser, ce qui peut
    faire jouer la politique de seuil du tenant et la double validation."""
    successes, failures = await rule_track_record(conn, rule_id)
    if failures < MIN_TRACK_RECORD or failures <= successes:
        return proposal
    return replace(
        proposal,
        confidence=round(proposal.confidence * DISOWNED_RULE_FACTOR, 3),
        notes=(
            *proposal.notes,
            f"Confiance réduite : dans ce tenant, la règle {rule_id} a été désavouée "
            f"{failures} fois pour {successes} correctif(s) approuvé(s).",
        ),
    )


def _origin(proposal: FixProposal) -> Origin:
    if proposal.parameters.get("reused_fix_id"):
        return "memory"
    return "rule" if proposal.rule_id else "llm"


async def _reuse(
    db: Database,
    tenant_id: UUID,
    recollections: list[memory.Recollection],
    workspace: Workspace,
    threshold: float,
) -> FixProposal | None:
    """Réapplique un correctif validé et vérifié pour une panne semblable (F-29), si le dépôt
    est exactement dans l'état où il s'appliquait : sinon le diff n'aurait plus de sens. Il
    repasse ensuite par la sandbox et la validation humaine, comme tout correctif."""
    for recollection in recollections:
        reused_id = (recollection.memory.fix or {}).get("fix_id")
        if recollection.score < threshold or not reused_id:
            continue
        async with db.tenant(tenant_id) as conn:
            cur = await conn.execute(
                "select id, incident_id, rule_id, form, summary, changes, confidence::float, "
                "notes, parameters from app.fixes where id = %s and status = 'applied'",
                (reused_id,),
            )
            fix = await cur.fetchone()
        if fix is None or not fix["changes"]:
            continue
        changes = tuple(FileChange(c["path"], c.get("before"), c["after"]) for c in fix["changes"])
        if not all(
            (c.path in workspace and workspace.read(c.path) == c.before)
            if c.before is not None
            else c.path not in workspace
            for c in changes
        ):
            continue
        return FixProposal(
            rule_id=fix["rule_id"],
            form=FixForm(fix["form"]),
            summary=fix["summary"],
            changes=changes,
            confidence=round(min(fix["confidence"], recollection.score), 3),
            notes=(
                f"Correctif déjà validé et vérifié pour une panne semblable (similarité "
                f"{recollection.score:.0%}, rapprochement : {recollection.match}) : réappliqué "
                "tel quel sur des fichiers identiques.",
                *fix["notes"],
            ),
            parameters={
                **(fix["parameters"] or {}),
                "reused_fix_id": str(fix["id"]),
                "reused_incident_id": str(fix["incident_id"]),
                "similarity": recollection.score,
            },
        )
    return None


async def _record(
    db: Database,
    tenant_id: UUID,
    incident_id: UUID,
    row: dict[str, Any],
    proposal: FixProposal | None,
    workspace: Workspace,
    attempt: int = 1,
) -> FixResult:
    impact = lineage.downstream(workspace, [c.path for c in proposal.changes]) if proposal else None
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
            origin=_origin(proposal),
            attempt=attempt,
            base_branch=workspace.branch,
            base_revision=workspace.revision,
            impact=impact.model_dump() if impact else None,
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
                "origin": _origin(proposal),
                "attempt": attempt,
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


async def escalate(
    db: Database,
    tenant_id: UUID,
    incident_id: UUID,
    attempts: int,
    reason: EscalationReason | None = None,
) -> EscalationReason:
    """Arrêt de l'agent : l'incident passe à un humain avec tout ce qui a été appris.
    Sans motif donné, c'est le budget de l'incident s'il est épuisé, sinon les tentatives."""
    async with db.tenant(tenant_id) as conn:
        if reason is None:
            reason = (await incident_budget(conn, incident_id)).exhausted or "attempts"
        await conn.execute(
            "update app.incidents set escalated_at = coalesce(escalated_at, now()), "
            "escalation_reason = %s, updated_at = now() where id = %s",
            (reason, incident_id),
        )
        cur = await conn.execute(
            """
            select f.attempt, f.origin, f.summary,
                   (select array_agg(c->>'name') from app.test_reports t,
                           jsonb_array_elements(t.checks) c
                    where t.fix_id = f.id and (c->>'passed') = 'false') as failed_checks
            from app.fixes f where f.incident_id = %s order by f.attempt
            """,
            (incident_id,),
        )
        tried = [
            {
                "attempt": r["attempt"],
                "origin": r["origin"],
                "summary": r["summary"],
                "failed_checks": r["failed_checks"] or [],
            }
            for r in await cur.fetchall()
        ]
        await audit.record(
            conn,
            AGENT,
            "agent.escalated",
            "incident",
            incident_id,
            {"attempts": attempts, "reason": reason, "tried": tried},
        )
    return reason
