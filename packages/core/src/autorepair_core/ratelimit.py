"""Limites de débit de l'API (chapitre 8, « Abus de l'API ») : par utilisateur, par clé d'API
et par tenant, sur des fenêtres d'une minute.

Les compteurs vivent dans PostgreSQL, partagés par toutes les instances de l'API : aucun
composant de plus à exploiter. Une requête refusée compte quand même, pour qu'un client qui
insiste ne retrouve pas sa capacité plus tôt.
"""

from dataclasses import dataclass
from uuid import UUID

from autorepair_core.db import Database

WINDOW_SECONDS = 60


@dataclass(frozen=True)
class RateDecision:
    allowed: bool
    # Bucket dépassé et secondes avant la prochaine fenêtre (0 si autorisé).
    bucket: str | None = None
    retry_after: int = 0


async def hit(
    db: Database, tenant_id: UUID, limits: dict[str, int], *, window: int = WINDOW_SECONDS
) -> RateDecision:
    """Compte une requête dans chaque bucket (`user:…`, `key:…`, `tenant`) et la refuse si
    l'un d'eux dépasse sa limite sur la fenêtre en cours (une minute par défaut)."""
    if not limits:
        return RateDecision(allowed=True)
    buckets = sorted(limits)
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            """
            insert into app.rate_counters (tenant_id, bucket, window_start, hits)
            select app.current_tenant_id(), b,
                   to_timestamp(floor(extract(epoch from now()) / %(w)s) * %(w)s), 1
            from unnest(%(buckets)s::text[]) as b
            on conflict (tenant_id, bucket, window_start)
              do update set hits = app.rate_counters.hits + 1
            returning bucket, hits,
              ceil(extract(epoch from window_start + make_interval(secs => %(w)s) - now()))::int
                as retry_after
            """,
            {"w": window, "buckets": buckets},
        )
        rows = await cur.fetchall()
    for row in sorted(rows, key=lambda r: r["bucket"]):
        if row["hits"] > limits[row["bucket"]]:
            return RateDecision(
                allowed=False, bucket=row["bucket"], retry_after=max(1, row["retry_after"])
            )
    return RateDecision(allowed=True)
