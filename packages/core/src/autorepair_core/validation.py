"""Validation humaine des correctifs et vérification après application (F-23, F-25).

Une décision est prise une seule fois par correctif, quel que soit le canal : interface, ou
fusion et fermeture de la Pull Request dans GitHub. Après fusion, le prochain run du pipeline
tranche : réussi, l'incident est résolu ; même échec, le correctif est annulé par une Pull
Request de retour arrière.
"""

from typing import Any, Literal
from uuid import UUID

from autorepair_core.agent import memory
from autorepair_core.db import Connection
from autorepair_core.detection.extract import normalize_message
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

Decision = Literal["approved", "rejected"]
Channel = Literal["web", "github", "email"]

AGENT = Actor(type="system")


class ValidationError(Exception):
    pass


class FixNotSubmittedError(ValidationError):
    """Seul un correctif soumis (Pull Request ouverte) peut être approuvé ou rejeté."""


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
    summary = f"{normalize_message(row['error_message'])[:500]} — {row['cause'] or ''}".strip(" —")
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


async def _drop_samples(conn: Connection, incident_id: UUID) -> None:
    """Les échantillons sont temporaires : supprimés à la clôture de l'incident (chapitre 8)."""
    await conn.execute(
        "delete from app.run_samples s using app.runs r "
        "where r.id = s.run_id and r.incident_id = %s",
        (incident_id,),
    )
    await conn.execute(
        "delete from app.run_files f using app.runs r where r.id = f.run_id and r.incident_id = %s",
        (incident_id,),
    )
