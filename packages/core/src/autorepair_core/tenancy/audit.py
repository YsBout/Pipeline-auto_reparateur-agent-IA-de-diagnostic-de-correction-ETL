"""Écriture et lecture du journal d'audit chaîné (F-33)."""

from datetime import datetime
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from autorepair_core.db import Connection, Database
from autorepair_core.tenancy.models import Actor, AuditEvent


async def record(
    conn: Connection,
    actor: Actor,
    action: str,
    object_type: str,
    object_id: object | None = None,
    data: dict[str, Any] | None = None,
) -> None:
    """Ajoute un événement au tenant du contexte courant, dans la transaction en cours."""
    await conn.execute(
        """
        insert into app.audit_events
          (tenant_id, actor_type, actor_id, action, object_type, object_id, data,
           created_at, hash)
        values (app.current_tenant_id(), %s, %s, %s, %s, %s, %s, now(), '')
        """,
        (
            actor.type,
            actor.id,
            action,
            object_type,
            None if object_id is None else str(object_id),
            Jsonb(data or {}),
        ),
    )


async def list_events(
    db: Database,
    tenant_id: UUID,
    user_id: UUID,
    *,
    after_seq: int = 0,
    before_seq: int | None = None,
    newest_first: bool = False,
    limit: int = 100,
) -> list[AuditEvent]:
    """Événements entre deux numéros de séquence ; du plus récent au plus ancien pour l'écran
    d'administration, dans l'ordre de la chaîne pour une lecture suivie."""
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            """
            select seq, actor_type, actor_id, action, object_type, object_id, data,
                   created_at, encode(hash, 'hex') as hash
            from app.audit_events
            where seq > %s and (%s::bigint is null or seq < %s)
            order by case when %s then -seq else seq end
            limit %s
            """,
            (after_seq, before_seq, before_seq, newest_first, limit),
        )
        return [AuditEvent.model_validate(row) for row in await cur.fetchall()]


async def verify_chain(db: Database, tenant_id: UUID) -> int | None:
    """Premier numéro de séquence altéré, ou None si la chaîne est intacte."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute("select app.verify_audit_chain(%s) as broken", (tenant_id,))
        row = await cur.fetchone()
        return None if row is None else row["broken"]


EXPORT_COLUMNS = [
    "seq", "created_at", "actor_type", "actor_id", "action", "object_type", "object_id", "data",
    "prev_hash", "hash",
]  # fmt: skip


async def export_rows(
    db: Database, tenant_id: UUID, user_id: UUID, *, since: datetime | None, until: datetime | None
) -> list[dict[str, Any]]:
    """Événements à exporter (F-33), empreintes comprises : la chaîne se revérifie ailleurs."""
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            """
            select seq, created_at, actor_type, actor_id, action, object_type, object_id, data,
                   encode(prev_hash, 'hex') as prev_hash, encode(hash, 'hex') as hash
            from app.audit_events
            where (%(since)s::timestamptz is null or created_at >= %(since)s)
              and (%(until)s::timestamptz is null or created_at < %(until)s)
            order by seq
            """,
            {"since": since, "until": until},
        )
        rows = await cur.fetchall()
        await record(
            conn,
            Actor(type="user", id=user_id),
            "audit.exported",
            "audit",
            None,
            {
                "events": len(rows),
                "since": str(since) if since else None,
                "until": str(until) if until else None,
            },
        )
    return [dict(row) for row in rows]
