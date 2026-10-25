import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status

from autorepair_api.deps import DbDep, require_service
from autorepair_core import openlineage
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import IngestResult, RunEvent
from autorepair_core.events import FIX_ROLLBACK, INCIDENT_OPENED, EventPublisher
from autorepair_core.tenancy.models import ServicePrincipal
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(prefix="/events", tags=["événements"])
logger = logging.getLogger(__name__)

Ingestor = Annotated[ServicePrincipal, Depends(require_service(Permission.EVENTS_INGEST))]


@router.post("/runs", status_code=status.HTTP_202_ACCEPTED)
async def ingest_run(
    event: RunEvent, principal: Ingestor, db: DbDep, request: Request
) -> IngestResult:
    """Webhook générique (F-05) : l'orchestrateur pousse le résultat d'un run.

    Authentification par clé d'API d'un compte de service portant `events:ingest`.
    Un run déjà reçu est accepté sans effet, pour que l'orchestrateur puisse réessayer.
    """
    result = await detection.ingest_run(db, principal.tenant_id, principal.actor, event)
    publisher: EventPublisher = request.app.state.publisher
    tenant = str(principal.tenant_id)
    events = [
        (FIX_ROLLBACK, {"tenant_id": tenant, "fix_id": str(f)}) for f in result.rollback_fixes
    ]
    if result.incident_created and result.incident_id is not None:
        events.append(
            (INCIDENT_OPENED, {"tenant_id": tenant, "incident_id": str(result.incident_id)})
        )
    for name, data in events:
        try:
            await publisher.publish(name, data)
        except Exception:
            # L'état est enregistré : la reprise planifiée relancera un incident non pris en charge.
            logger.exception("publication de %s impossible", name)
    return result


@router.post("/lineage", status_code=status.HTTP_202_ACCEPTED)
async def ingest_lineage(
    event: openlineage.RunEvent, principal: Ingestor, db: DbDep
) -> openlineage.LineageReceived:
    """Événement OpenLineage (F-31) : arêtes job -> jeux de données lus et écrits, pour
    l'analyse d'impact en aval. Transport HTTP OpenLineage : `url` = adresse de l'API,
    `endpoint` = `v1/events/lineage`, clé d'API `events:ingest` en `Bearer`."""
    return await openlineage.record(db, principal.tenant_id, event)
