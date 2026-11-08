"""Tâches périodiques qui servent plusieurs tenants : chacun est traité à part.

Une panne chez un tenant (connecteur injoignable, canal mal configuré, donnée inattendue)
est journalisée et signalée à Sentry, puis la tâche passe au suivant : elle ne prive plus
les autres tenants de leur scrutation, de leurs alertes ou de leurs webhooks.
"""

import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from uuid import UUID

from autorepair_core import observability

logger = logging.getLogger(__name__)


@dataclass
class Outcome[R]:
    results: list[R] = field(default_factory=list)
    failed: int = 0


async def for_each[T, R](
    job: str,
    items: Iterable[T],
    work: Callable[[T], Awaitable[R]],
    tenant_of: Callable[[T], UUID],
    expected: tuple[type[Exception], ...] = (),
) -> Outcome[R]:
    """Applique `work` à chaque élément. Une erreur `expected` (déjà notée par `work`, par
    exemple sur l'état du connecteur) est seulement comptée ; toute autre est en plus
    journalisée et signalée."""
    outcome: Outcome[R] = Outcome()
    for item in items:
        try:
            outcome.results.append(await work(item))
        except expected:
            outcome.failed += 1
        except Exception as exc:
            outcome.failed += 1
            tenant_id = tenant_of(item)
            logger.exception("%s : échec pour le tenant %s", job, tenant_id)
            observability.report(exc, tenant_id=tenant_id, job=job)
    return outcome


async def for_each_tenant[R](
    job: str, tenants: Iterable[UUID], work: Callable[[UUID], Awaitable[R]]
) -> Outcome[R]:
    return await for_each(job, tenants, work, lambda tenant: tenant)


def add_up(results: Iterable[dict[str, int]], keys: Iterable[str]) -> dict[str, int]:
    """Totaux de compteurs renvoyés tenant par tenant."""
    rows = list(results)
    return {key: sum(row.get(key, 0) for row in rows) for key in keys}
