"""Validation humaine des correctifs : file de validation, décision et vérification après
application (F-21, F-23, F-25).

Une décision est prise une seule fois par correctif, quel que soit le canal : interface, ou
fusion et fermeture de la Pull Request dans GitHub. Après fusion, le prochain run du pipeline
tranche : réussi, l'incident est résolu ; même échec, le correctif est annulé par une Pull
Request de retour arrière.
"""

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel

from autorepair_core.administration import policy_for
from autorepair_core.agent import memory
from autorepair_core.db import Connection, Database
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

Decision = Literal["approved", "rejected"]
Channel = Literal["web", "github", "email"]
ApprovalOutcome = Literal["approved", "awaiting_second_approval"]
_RISK_RANK = {"low": 0, "medium": 1, "high": 2}

AGENT = Actor(type="system")


class ValidationError(Exception):
    pass


class FixNotSubmittedError(ValidationError):
    """Seul un correctif soumis (Pull Request ouverte) peut être approuvé ou rejeté."""


class FourEyesError(ValidationError):
    """Politique « quatre yeux » : l'auteur de l'incident ne peut pas approuver son correctif."""


class AlreadyApprovedError(ValidationError):
    pass


class ApprovalRules(BaseModel):
    required: int
    approvers: list[UUID]
    # Utilisateur qui a déclenché l'incident, s'il s'agit d'une personne.
    trigger_user_id: UUID | None
    four_eyes: bool


async def approval_rules(conn: Connection, fix_id: UUID) -> ApprovalRules:
    """Approbations exigées pour ce correctif (F-24) et celles déjà données."""
    policy = await policy_for(conn)
    cur = await conn.execute(
        """
        select f.risk ->> 'level' as risk,
               (select e.actor_id from app.audit_events e
                where e.action = 'incident.opened' and e.object_id = f.incident_id::text
                  and e.actor_type = 'user'
                order by e.seq limit 1) as trigger_user_id,
               coalesce((select array_agg(a.actor_id order by a.created_at)
                         from app.fix_approvals a where a.fix_id = f.id), '{}') as approvers
        from app.fixes f where f.id = %s
        """,
        (fix_id,),
    )
    row = await cur.fetchone()
    if row is None:
        raise FixNotSubmittedError(fix_id)
    threshold = policy.dual_approval_risk
    dual = threshold is not None and _RISK_RANK.get(row["risk"] or "", -1) >= _RISK_RANK[threshold]
    return ApprovalRules(
        required=2 if dual else 1,
        approvers=list(row["approvers"]),
        trigger_user_id=row["trigger_user_id"],
        four_eyes=policy.four_eyes,
    )


async def check_approver(conn: Connection, fix_id: UUID, actor_id: UUID) -> ApprovalRules:
    """Refuse une approbation interdite par la politique, avant toute action chez l'hébergeur."""
    rules = await approval_rules(conn, fix_id)
    if rules.four_eyes and rules.trigger_user_id == actor_id:
        raise FourEyesError(
            "politique « quatre yeux » : l'auteur de l'incident ne peut pas l'approuver"
        )
    if actor_id in rules.approvers:
        raise AlreadyApprovedError(
            "vous avez déjà approuvé ce correctif : un second validateur est requis"
        )
    return rules


async def record_approval(
    conn: Connection, fix_id: UUID, actor_id: UUID, channel: Channel
) -> ApprovalOutcome:
    """Première approbation d'un correctif qui en exige deux : elle est enregistrée, la Pull
    Request reste ouverte. Renvoie « approved » quand celle-ci complète le compte : l'appelant
    fusionne alors la Pull Request puis enregistre la décision."""
    cur = await conn.execute("select status from app.fixes where id = %s for update", (fix_id,))
    fix = await cur.fetchone()
    if fix is None or fix["status"] != "submitted":
        raise FixNotSubmittedError(fix_id)
    rules = await check_approver(conn, fix_id, actor_id)
    if len(rules.approvers) + 1 >= rules.required:
        return "approved"
    await conn.execute(
        "insert into app.fix_approvals (tenant_id, fix_id, actor_id, channel) "
        "values (app.current_tenant_id(), %s, %s, %s)",
        (fix_id, actor_id, channel),
    )
    await audit.record(
        conn,
        Actor(type="user", id=actor_id),
        "fix.approval_recorded",
        "fix",
        fix_id,
        {"channel": channel, "approvals": len(rules.approvers) + 1, "required": rules.required},
    )
    return "awaiting_second_approval"


async def record_decision(
    conn: Connection,
    fix_id: UUID,
    decision: Decision,
    *,
    channel: Channel,
    actor_id: UUID | None = None,
    actor_login: str | None = None,
    comment: str | None = None,
) -> bool:
    """Enregistre la décision et ses effets. Faux si une décision existait déjà."""
    if decision == "rejected" and not (comment or "").strip():
        raise ValidationError("un commentaire est obligatoire pour rejeter un correctif")
    cur = await conn.execute(
        "select f.status, f.incident_id, f.pr_url from app.fixes f where f.id = %s for update",
        (fix_id,),
    )
    fix = await cur.fetchone()
    if fix is None:
        raise FixNotSubmittedError(fix_id)

    cur = await conn.execute(
        """
        insert into app.validations
          (tenant_id, fix_id, decision, channel, actor_id, actor_login, comment, pr_url)
        values (app.current_tenant_id(), %s, %s, %s, %s, %s, %s, %s)
        on conflict (tenant_id, fix_id) do nothing
        returning id
        """,
        (fix_id, decision, channel, actor_id, actor_login, comment, fix["pr_url"]),
    )
    if await cur.fetchone() is None:
        return False
    if fix["status"] != "submitted":
        raise FixNotSubmittedError(fix_id)

    actor = Actor(type="user", id=actor_id) if actor_id else AGENT
    if decision == "approved":
        rules = await approval_rules(conn, fix_id)
        if actor_id is not None and actor_id not in rules.approvers:
            await conn.execute(
                "insert into app.fix_approvals (tenant_id, fix_id, actor_id, channel) "
                "values (app.current_tenant_id(), %s, %s, %s) on conflict do nothing",
                (fix_id, actor_id, channel),
            )
        elif actor_id is None and len(rules.approvers) + 1 < rules.required:
            # Fusion faite directement chez l'hébergeur, sans les approbations exigées : on ne
            # peut pas l'annuler, mais l'écart à la politique reste visible et notifiable.
            await audit.record(
                conn,
                AGENT,
                "fix.approval_policy_bypassed",
                "fix",
                fix_id,
                {
                    "channel": channel,
                    "login": actor_login,
                    "approvals": len(rules.approvers),
                    "required": rules.required,
                },
            )
        await conn.execute(
            "update app.fixes set status = 'applied', updated_at = now() where id = %s", (fix_id,)
        )
        await conn.execute(
            "update app.incidents set status = 'verifying', updated_at = now() where id = %s",
            (fix["incident_id"],),
        )
    else:
        await conn.execute(
            "update app.fixes set status = 'rejected', updated_at = now() where id = %s", (fix_id,)
        )
        await conn.execute(
            "update app.incidents set status = 'rejected', resolved_at = now(), updated_at = now() "
            "where id = %s",
            (fix["incident_id"],),
        )
        await _remember(conn, fix_id, "rejected")
        await _drop_samples(conn, fix["incident_id"])
    await audit.record(
        conn,
        actor,
        f"fix.{decision}",
        "fix",
        fix_id,
        {"channel": channel, "login": actor_login, "comment": comment},
    )
    return True


async def verify_after_run(
    conn: Connection,
    pipeline_id: UUID,
    *,
    succeeded: bool,
    detection_signature: str | None,
) -> dict[str, list[UUID]]:
    """Vérification par le run suivant (F-25). Renvoie les incidents résolus et les correctifs
    à annuler."""
    cur = await conn.execute(
        """
        select i.id as incident_id, i.detection_signature, f.id as fix_id
        from app.incidents i
        join app.fixes f on f.incident_id = i.id and f.status = 'applied'
        where i.pipeline_id = %s and i.status = 'verifying'
        for update of i, f
        """,
        (pipeline_id,),
    )
    resolved: list[UUID] = []
    rollbacks: list[UUID] = []
    for row in await cur.fetchall():
        if succeeded:
            await conn.execute(
                "update app.incidents set status = 'resolved', resolved_at = now(), "
                "updated_at = now() where id = %s",
                (row["incident_id"],),
            )
            await _remember(conn, row["fix_id"], "fixed")
            await _drop_samples(conn, row["incident_id"])
            await audit.record(conn, AGENT, "incident.resolved", "incident", row["incident_id"])
            resolved.append(row["incident_id"])
        elif row["detection_signature"] == detection_signature:
            # Le même échec revient : le correctif n'a pas réparé. L'incident repasse à l'humain.
            await conn.execute(
                "update app.fixes set status = 'rolled_back', updated_at = now() where id = %s",
                (row["fix_id"],),
            )
            await conn.execute(
                "update app.incidents set status = 'diagnosed', updated_at = now() where id = %s",
                (row["incident_id"],),
            )
            await _remember(conn, row["fix_id"], "failed")
            await audit.record(
                conn,
                AGENT,
                "fix.verification_failed",
                "fix",
                row["fix_id"],
                {"incident_id": str(row["incident_id"])},
            )
            rollbacks.append(row["fix_id"])
    return {"resolved": resolved, "rollbacks": rollbacks}


# Retour humain (F-30) -------------------------------------------------------------------

Verdict = Literal["good", "bad"]
JUDGEABLE = ("applied", "rejected", "rolled_back")


async def _sync_memory_feedback(conn: Connection, fix_id: UUID) -> None:
    """Le souvenir du correctif porte le dernier avis donné ; un « mauvais » l'écarte."""
    await conn.execute(
        """
        update app.incident_memories set feedback = (
          select verdict from app.fix_feedback where fix_id = %(fix)s
          order by created_at desc limit 1
        )
        where fix ->> 'fix_id' = %(fix_text)s
        """,
        {"fix": fix_id, "fix_text": str(fix_id)},
    )


async def record_feedback(
    db: Database,
    tenant_id: UUID,
    user_id: UUID,
    fix_id: UUID,
    verdict: Verdict,
    comment: str | None = None,
) -> None:
    """Avis d'un validateur sur un correctif décidé : appliqué, rejeté ou annulé."""
    if verdict == "bad" and not (comment or "").strip():
        raise ValidationError("dites ce qui n'allait pas : un commentaire est requis")
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute("select status from app.fixes where id = %s", (fix_id,))
        fix = await cur.fetchone()
        if fix is None or fix["status"] not in JUDGEABLE:
            raise FixNotSubmittedError(fix_id)
        await conn.execute(
            """
            insert into app.fix_feedback (tenant_id, fix_id, actor_id, verdict, comment)
            values (app.current_tenant_id(), %s, %s, %s, %s)
            on conflict (tenant_id, fix_id, actor_id) do update
              set verdict = excluded.verdict, comment = excluded.comment, created_at = now()
            """,
            (fix_id, user_id, verdict, (comment or "").strip() or None),
        )
        await _sync_memory_feedback(conn, fix_id)
        await audit.record(
            conn,
            Actor(type="user", id=user_id),
            "fix.feedback",
            "fix",
            fix_id,
            {"verdict": verdict, "comment": comment},
        )


async def rule_track_record(conn: Connection, rule_id: str) -> tuple[int, int]:
    """(réussites, désaveux) d'une règle du catalogue dans le tenant : correctifs appliqués
    sans avis négatif, contre correctifs rejetés, annulés ou jugés mauvais."""
    cur = await conn.execute(
        """
        select count(*) filter (where f.status = 'applied' and fb.verdict is distinct from 'bad')
                 as successes,
               count(*) filter (where f.status in ('rejected', 'rolled_back')
                                   or fb.verdict = 'bad') as failures
        from app.fixes f
        left join lateral (
          select verdict from app.fix_feedback x where x.fix_id = f.id
          order by x.created_at desc limit 1
        ) fb on true
        where f.rule_id = %s
        """,
        (rule_id,),
    )
    row = await cur.fetchone()
    return (int(row["successes"]), int(row["failures"])) if row else (0, 0)


async def _remember(conn: Connection, fix_id: UUID, outcome: memory.Outcome) -> None:
    cur = await conn.execute(
        """
        select i.id as incident_id, i.signature, i.category, i.error_message, d.subcategory,
               d.cause, f.rule_id, f.form, f.summary, f.parameters
        from app.fixes f
        join app.incidents i on i.id = f.incident_id
        left join app.diagnoses d on d.id = f.diagnosis_id
        where f.id = %s
        """,
        (fix_id,),
    )
    row = await cur.fetchone()
    if row is None or row["signature"] is None:
        return
    fix: dict[str, Any] = {
        "fix_id": str(fix_id),
        "rule_id": row["rule_id"],
        "form": row["form"],
        "summary": row["summary"],
        "parameters": row["parameters"],
    }
    # Résumé nettoyé : erreur sans ses valeurs variables, et cause. Aucune donnée brute.
    summary = memory.summarize(row["error_message"], row["cause"])
    await memory.remember(
        conn,
        incident_id=row["incident_id"],
        signature=row["signature"],
        category=row["category"],
        subcategory=row["subcategory"],
        summary=summary,
        fix=fix,
        outcome=outcome,
    )
    await _sync_memory_feedback(conn, fix_id)


async def _drop_samples(conn: Connection, incident_id: UUID) -> None:
    """Les échantillons sont temporaires : supprimés à la clôture de l'incident (chapitre 8),
    sauf conservation demandée par le tenant (30 jours au plus, purge planifiée)."""
    if (await policy_for(conn)).keep_samples:
        return
    await conn.execute(
        "delete from app.run_samples s using app.runs r "
        "where r.id = s.run_id and r.incident_id = %s",
        (incident_id,),
    )
    await conn.execute(
        "delete from app.run_files f using app.runs r where r.id = f.run_id and r.incident_id = %s",
        (incident_id,),
    )


# File de validation (F-21) -------------------------------------------------------------

RiskFilter = Literal["low", "medium", "high"]


class ApprovalInfo(BaseModel):
    actor_id: UUID
    email: str | None
    created_at: datetime


class PendingFix(BaseModel):
    """Ce qu'un validateur doit voir pour décider : diagnostic, diff, preuve, confiance, impact."""

    fix_id: UUID
    incident_id: UUID
    pipeline_id: UUID
    pipeline_name: str
    category: str | None
    subcategory: str | None
    cause: str | None
    explanation: str | None = None
    error_message: str
    summary: str
    origin: str
    rule_id: str | None
    form: str
    diff: str
    notes: list[str]
    confidence: float
    risk: dict[str, Any] | None
    test_passed: bool | None
    checks: list[dict[str, Any]]
    pr_url: str | None
    pr_skipped_reason: str | None = None
    submitted_at: datetime
    # Double validation (F-24) : approbations reçues, nombre exigé, et ce qui empêche
    # l'appelant d'approuver (auteur de l'incident, approbation déjà donnée).
    approvals: list[ApprovalInfo] = []
    required_approvals: int = 1
    approval_blocked: str | None = None


class ValidationQueue(BaseModel):
    items: list[PendingFix]
    total: int
    by_risk: dict[str, int]
    # Vrai si l'appelant peut approuver ou rejeter (permission fixes:approve).
    can_decide: bool


async def pending_fixes(
    db: Database,
    tenant_id: UUID,
    user_id: UUID,
    *,
    can_decide: bool,
    pipeline_id: UUID | None = None,
    risk: RiskFilter | None = None,
    limit: int = 50,
) -> ValidationQueue:
    """Correctifs soumis qui attendent une décision, du plus ancien au plus récent."""
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            """
            select f.id as fix_id, f.incident_id, i.pipeline_id, p.name as pipeline_name,
                   d.category, d.subcategory, d.cause, d.explanation, i.error_message,
                   f.summary, f.origin,
                   f.rule_id, f.form, f.diff, f.notes, f.confidence::float, f.risk,
                   t.passed as test_passed, coalesce(t.checks, '[]'::jsonb) as checks,
                   f.pr_url, f.pr_skipped_reason, f.updated_at as submitted_at,
                   coalesce((select jsonb_agg(jsonb_build_object(
                               'actor_id', a.actor_id, 'email', u.email,
                               'created_at', a.created_at) order by a.created_at)
                             from app.fix_approvals a left join app.users u on u.id = a.actor_id
                             where a.fix_id = f.id), '[]'::jsonb) as approvals
            from app.fixes f
            join app.incidents i on i.id = f.incident_id
            join app.pipelines p on p.id = i.pipeline_id
            left join app.diagnoses d on d.id = f.diagnosis_id
            left join lateral (
              select r.passed, r.checks from app.test_reports r
              where r.fix_id = f.id order by r.created_at desc limit 1
            ) t on true
            where f.status = 'submitted'
              and (%(pipeline)s::uuid is null or i.pipeline_id = %(pipeline)s)
              and (%(risk)s::text is null or f.risk ->> 'level' = %(risk)s)
            order by f.updated_at, f.id
            limit %(limit)s
            """,
            {"pipeline": pipeline_id, "risk": risk, "limit": limit},
        )
        items = [PendingFix.model_validate(row) for row in await cur.fetchall()]
        for item in items:
            rules = await approval_rules(conn, item.fix_id)
            item.required_approvals = rules.required
            if rules.four_eyes and rules.trigger_user_id == user_id:
                item.approval_blocked = "four_eyes"
            elif user_id in rules.approvers:
                item.approval_blocked = "already_approved"
        cur = await conn.execute(
            """
            select coalesce(f.risk ->> 'level', 'unknown') as level, count(*) as n
            from app.fixes f
            join app.incidents i on i.id = f.incident_id
            where f.status = 'submitted'
              and (%(pipeline)s::uuid is null or i.pipeline_id = %(pipeline)s)
            group by 1
            """,
            {"pipeline": pipeline_id},
        )
        by_risk = {row["level"]: row["n"] for row in await cur.fetchall()}
    total = by_risk.get(risk, 0) if risk else sum(by_risk.values())
    return ValidationQueue(items=items, total=total, by_risk=by_risk, can_decide=can_decide)


async def reminder_delay_hours(db: Database, tenant_id: UUID) -> int | None:
    """Délai avant de relancer les validateurs d'un correctif soumis ; None : pas de rappel."""
    async with db.tenant(tenant_id) as conn:
        return (await policy_for(conn)).validation_reminder_hours


async def remind_pending(db: Database, tenant_id: UUID, incident_id: UUID, reminder: int) -> bool:
    """Relance les validateurs si le correctif soumis de l'incident attend toujours une
    décision. Renvoie False quand il n'y a plus rien à attendre : l'attente s'arrête."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            """
            select id, pr_url, updated_at from app.fixes
            where incident_id = %s and status = 'submitted'
            order by attempt desc limit 1
            """,
            (incident_id,),
        )
        fix = await cur.fetchone()
        if fix is None:
            return False
        elapsed = int((datetime.now(UTC) - fix["updated_at"]).total_seconds() // 3600)
        await audit.record(
            conn,
            AGENT,
            "fix.validation_reminder",
            "fix",
            fix["id"],
            {"reminder": reminder, "hours": elapsed, "pr_url": fix["pr_url"]},
        )
    return True
