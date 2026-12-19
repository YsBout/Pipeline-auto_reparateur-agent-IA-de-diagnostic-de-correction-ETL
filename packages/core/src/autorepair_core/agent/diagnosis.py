"""Exécution de l'étape 2 sur un incident et enregistrement du diagnostic (F-11, F-13)."""

from dataclasses import replace
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from autorepair_core.agent.analysis import DOUBTFUL_CONFIDENCE, analyze
from autorepair_core.agent.assist import llm_explain, llm_qualify
from autorepair_core.agent.budget import start_clock
from autorepair_core.agent.qualify import Category, Qualification, qualify, signature_for
from autorepair_core.agent_profiles import agent_profile_of, policy_for_pipeline
from autorepair_core.db import Database, fetch_one
from autorepair_core.llm.gateway import Gateway
from autorepair_core.pipelines import agent_is_active
from autorepair_core.sandbox.samples import incident_samples
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

AGENT = Actor(type="system")

Outcome = Literal["diagnosed", "already_handled", "agent_paused", "not_found"]


class Diagnosis(BaseModel):
    id: UUID
    category: Category
    subcategory: str | None
    signature: str
    cause: str
    # Reformulation par le LLM pour un lecteur non spécialiste (F-13) ; None sans profil affecté.
    explanation: str | None = None
    confidence: float
    evidence: dict[str, Any]
    method: Literal["rules", "llm"]
    rule_id: str | None
    created_at: datetime


class QualifyResult(BaseModel):
    outcome: Outcome
    diagnosis: Diagnosis | None = None


async def qualify_incident(
    db: Database, tenant_id: UUID, incident_id: UUID, gateway: Gateway | None = None
) -> QualifyResult:
    """Qualifie un incident ouvert. Moteur « graphe d'états » (défaut) : règles d'abord, LLM
    seulement pour une panne inconnue. Moteur « LLM » : le modèle d'abord, les règles en repli.
    Rejouable sans effet : Inngest peut relancer l'étape."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(_INCIDENT, (incident_id,))
        incident = await cur.fetchone()
        if incident is None:
            return QualifyResult(outcome="not_found")
        if incident["status"] != "open":
            return QualifyResult(outcome="already_handled")
        if not await agent_is_active(conn, incident["pipeline_id"], incident_id):
            return QualifyResult(outcome="agent_paused")
        # Le budget de durée de l'incident court à partir d'ici.
        await start_clock(conn, incident_id)
        tables = await incident_samples(conn, incident_id)
        # Politique du tenant, avec le profil d'agent du pipeline s'il en a un.
        policy = await policy_for_pipeline(conn, incident["pipeline_id"])
        agent_profile = await agent_profile_of(conn, incident["pipeline_id"])
    # Modèles du profil d'agent du pipeline d'abord, ceux du tenant en repli.
    if gateway is not None:
        gateway = gateway.for_agent_profile(agent_profile)

    result = qualify(
        error_type=incident["error_type"],
        message=incident["error_message"],
        traceback=incident["traceback"],
        logs=incident["logs"],
        dataset=incident["dataset"],
    )
    method, llm_profile = "rules", None
    explanation, explanation_profile = None, None
    # Hors transaction : l'appel au modèle peut durer, l'incident n'est pas verrouillé.
    error = {k: incident[k] for k in ("error_type", "error_message", "traceback", "logs")}
    llm_first = policy.agent_engine == "llm"
    if (llm_first or result.category is Category.UNKNOWN) and gateway is not None:
        answer = await llm_qualify(
            gateway, tenant_id, incident_id, error, tables, policy.sensitive_columns
        )
        if answer is not None:
            value, llm_profile = answer
            category = Category(value.category)
            result = Qualification(
                category=category,
                subcategory=value.subcategory,
                confidence=value.confidence,
                cause=value.cause,
                evidence={
                    **dict(value.evidence),
                    **({"dataset": incident["dataset"]} if incident["dataset"] else {}),
                },
                signature=signature_for(category, value.subcategory, incident["error_message"]),
                rule_id=None,
            )
            method = "llm"
    if method == "rules" and result.category is not Category.UNKNOWN and gateway is not None:
        # La cause d'une règle est un gabarit : le modèle la reformule, sans la changer. Une
        # cause venue du LLM est déjà rédigée en langage clair.
        explained = await llm_explain(
            gateway,
            tenant_id,
            incident_id,
            {
                "category": result.category,
                "subcategory": result.subcategory,
                "cause": result.cause,
                "confidence": result.confidence,
                "evidence": result.evidence,
            },
            error,
            policy.sensitive_columns,
        )
        if explained is not None:
            explanation, explanation_profile = explained

    # Agent analyste de données (désactivé par défaut) : confronte la cause à l'échantillon.
    # Il ne change pas la catégorie ; un doute abaisse la confiance (docs/SYSTEME_MULTI_AGENT.md).
    analysis = await analyze(
        gateway, policy, tenant_id, incident_id,
        diagnosis={
            "category": result.category, "subcategory": result.subcategory,
            "cause": result.cause, "evidence": result.evidence,
        },
        error=error, tables=tables,
    )  # fmt: skip
    if analysis is not None:
        result = replace(
            result,
            confidence=(
                result.confidence
                if analysis.confirmed
                else min(result.confidence, DOUBTFUL_CONFIDENCE)
            ),
            evidence={
                **result.evidence,
                **({"analyse": " ; ".join(analysis.observations)} if analysis.observations else {}),
            },
        )

    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "select status from app.incidents where id = %s for update", (incident_id,)
        )
        current = await cur.fetchone()
        if current is None or current["status"] != "open":
            return QualifyResult(outcome="already_handled")
        cur = await conn.execute(
            """
            insert into app.diagnoses
              (tenant_id, incident_id, category, subcategory, signature, cause, explanation,
               confidence, evidence, method, rule_id)
            values (app.current_tenant_id(), %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            returning id, category, subcategory, signature, cause, explanation,
                      confidence::float, evidence, method, rule_id, created_at
            """,
            (
                incident_id,
                result.category,
                result.subcategory,
                result.signature,
                result.cause,
                explanation,
                result.confidence,
                Jsonb(result.evidence),
                method,
                result.rule_id,
            ),
        )
        diagnosis = Diagnosis.model_validate(await fetch_one(cur))
        await conn.execute(
            """
            update app.incidents
            set category = %s, signature = %s, status = 'diagnosed', updated_at = now()
            where id = %s
            """,
            (result.category, result.signature, incident_id),
        )
        await audit.record(
            conn,
            AGENT,
            "incident.diagnosed",
            "incident",
            incident_id,
            {
                "category": result.category,
                "subcategory": result.subcategory,
                "confidence": result.confidence,
                "method": method,
                "rule_id": result.rule_id,
                "llm_profile_id": str(llm_profile) if llm_profile else None,
                "explanation_profile_id": str(explanation_profile) if explanation_profile else None,
            },
        )
        if analysis is not None:
            await audit.record(
                conn, AGENT, "incident.analyzed", "incident", incident_id,
                {
                    "verdict": "confirmed" if analysis.confirmed else "doubtful",
                    "observations": list(analysis.observations),
                    "confidence": result.confidence,
                },
            )  # fmt: skip
    return QualifyResult(outcome="diagnosed", diagnosis=diagnosis)


_INCIDENT = """
    select i.status, i.pipeline_id, i.error_type, i.error_message, i.traceback, i.dataset,
           (select r.logs from app.runs r where r.incident_id = i.id
            order by r.received_at desc limit 1) as logs
    from app.incidents i
    where i.id = %s
"""


async def latest_diagnosis(
    db: Database, tenant_id: UUID, user_id: UUID, incident_id: UUID
) -> Diagnosis | None:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            """
            select id, category, subcategory, signature, cause, explanation, confidence::float,
                   evidence, method, rule_id, created_at
            from app.diagnoses where incident_id = %s
            order by created_at desc limit 1
            """,
            (incident_id,),
        )
        row = await cur.fetchone()
    return None if row is None else Diagnosis.model_validate(row)
