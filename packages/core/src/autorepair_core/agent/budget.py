"""Budget de l'agent par incident (chapitre 4) : plafond de jetons LLM et durée maximale.

Les deux limites viennent de la politique du tenant. Une fois l'une d'elles atteinte, l'agent
n'appelle plus de modèle pour cet incident et ne propose plus de nouvelle tentative : il passe
la main à un humain, avec le motif. La durée court depuis le début du travail de l'agent sur
l'incident, pas depuis sa détection (un incident peut attendre sa prise en charge).
"""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from autorepair_core.administration import policy_for
from autorepair_core.db import Connection, fetch_one

Exhausted = Literal["tokens", "duration"]


class IncidentBudget(BaseModel):
    tokens_used: int
    token_limit: int | None
    elapsed_minutes: float
    max_minutes: int
    exhausted: Exhausted | None


async def start_clock(conn: Connection, incident_id: UUID) -> None:
    """Note le début du travail de l'agent ; une reprise ne le remet pas à zéro."""
    await conn.execute(
        "update app.incidents set agent_started_at = coalesce(agent_started_at, now()) "
        "where id = %s",
        (incident_id,),
    )


async def incident_budget(conn: Connection, incident_id: UUID) -> IncidentBudget:
    policy = await policy_for(conn)
    cur = await conn.execute(
        """
        select coalesce(i.agent_started_at, i.created_at) as started,
               (select coalesce(sum(c.prompt_tokens + c.completion_tokens), 0)
                from app.llm_calls c where c.incident_id = i.id) as tokens
        from app.incidents i where i.id = %s
        """,
        (incident_id,),
    )
    row = await fetch_one(cur)
    elapsed = (datetime.now(UTC) - row["started"]).total_seconds() / 60
    tokens = int(row["tokens"])
    exhausted: Exhausted | None = None
    if policy.incident_token_budget is not None and tokens >= policy.incident_token_budget:
        exhausted = "tokens"
    elif elapsed >= policy.incident_max_minutes:
        exhausted = "duration"
    return IncidentBudget(
        tokens_used=tokens,
        token_limit=policy.incident_token_budget,
        elapsed_minutes=round(elapsed, 2),
        max_minutes=policy.incident_max_minutes,
        exhausted=exhausted,
    )
