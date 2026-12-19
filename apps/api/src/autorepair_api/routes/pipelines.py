from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from autorepair_api.deps import (
    DbDep,
    IdentityDep,
    MembershipDep,
    RecentIdentityDep,
    recent_identity,
    require,
)
from autorepair_api.schemas import AgentSwitch, IncidentDetail, PipelineCreate, PipelineUpdate
from autorepair_core import agent_profiles, openlineage, pipelines
from autorepair_core.agent import bench, diagnosis, verify
from autorepair_core.agent_profiles import AgentProfile, AgentProfileSettings
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import Incident, TimelineEvent
from autorepair_core.events import BENCH_REQUESTED, INCIDENT_OPENED, EventPublisher
from autorepair_core.fixes.service import list_fixes
from autorepair_core.llm.profiles import ProfileError, ProfileNotFoundError
from autorepair_core.pipelines import Pipeline
from autorepair_core.tenancy.models import Actor, TenantMembership
from autorepair_core.tenancy.permissions import Permission

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["pipelines"])

ManageConnectors = Annotated[TenantMembership, Depends(require(Permission.CONNECTORS_MANAGE))]
ManagePolicies = Annotated[TenantMembership, Depends(require(Permission.POLICIES_MANAGE))]
ReadIncidents = Annotated[TenantMembership, Depends(require(Permission.INCIDENTS_READ))]
RunDiagnostics = Annotated[TenantMembership, Depends(require(Permission.DIAGNOSTICS_RUN))]


@router.post("/pipelines", status_code=status.HTTP_201_CREATED)
async def create_pipeline(
    tenant_id: UUID,
    body: PipelineCreate,
    membership: ManageConnectors,
    identity: IdentityDep,
    db: DbDep,
) -> Pipeline:
    return await pipelines.create_pipeline(
        db,
        tenant_id,
        Actor(type="user", id=identity.user_id),
        name=body.name,
        orchestrator=body.orchestrator,
        external_id=body.external_id,
        repository=body.repository,
        autonomy_level=body.autonomy_level,
    )


@router.get("/pipelines")
async def list_pipelines(
    tenant_id: UUID, membership: MembershipDep, identity: IdentityDep, db: DbDep
) -> list[Pipeline]:
    return await pipelines.list_pipelines(db, tenant_id, identity.user_id)


@router.patch("/pipelines/{pipeline_id}")
async def update_pipeline(
    tenant_id: UUID,
    pipeline_id: UUID,
    body: PipelineUpdate,
    membership: ManagePolicies,
    identity: IdentityDep,
    db: DbDep,
) -> Pipeline:
    """Nom, dépôt, niveau d'autonomie (0 ou 1 au MVP) et arrêt d'urgence du pipeline.
    Changer le niveau d'autonomie est une action sensible : authentification récente exigée."""
    if body.autonomy_level is not None:
        recent_identity(identity)
    return await pipelines.update_pipeline(
        db,
        tenant_id,
        Actor(type="user", id=identity.user_id),
        pipeline_id,
        name=body.name,
        repository=body.repository,
        git_provider=body.git_provider,
        autonomy_level=body.autonomy_level,
        agent_paused=body.agent_paused,
    )


class PipelineDeleted(BaseModel):
    incidents: int
    runs: int
    channels_disabled: int


@router.delete("/pipelines/{pipeline_id}")
async def delete_pipeline(
    tenant_id: UUID, pipeline_id: UUID, membership: ManageConnectors,
    identity: RecentIdentityDep, db: DbDep,
) -> PipelineDeleted:  # fmt: skip
    """Supprime le pipeline, ses incidents, exécutions et contrats de données. Refusé (409)
    tant qu'un correctif attend une décision. Action sensible : authentification récente."""
    try:
        summary = await pipelines.delete_pipeline(
            db, tenant_id, Actor(type="user", id=identity.user_id), pipeline_id
        )
    except pipelines.PipelineNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "pipeline introuvable") from exc
    except pipelines.PipelineDeletionRefusedError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return PipelineDeleted(**summary)


class AgentProfileAssignment(BaseModel):
    agent_profile_id: UUID | None


@router.get("/agent-profiles")
async def list_agent_profiles(
    tenant_id: UUID, membership: MembershipDep, identity: IdentityDep, db: DbDep
) -> list[AgentProfile]:
    """Profils d'agent du tenant (docs/SYSTEME_MULTI_AGENT.md), avec leurs pipelines."""
    return await agent_profiles.list_agent_profiles(db, tenant_id, identity.user_id)


@router.post("/agent-profiles", status_code=status.HTTP_201_CREATED)
async def create_agent_profile(
    tenant_id: UUID, body: AgentProfileSettings, membership: ManagePolicies,
    identity: IdentityDep, db: DbDep,
) -> AgentProfile:  # fmt: skip
    try:
        return await agent_profiles.create_agent_profile(
            db, tenant_id, Actor(type="user", id=identity.user_id), body
        )
    except agent_profiles.AgentProfileNameTakenError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "un profil porte déjà ce nom") from exc
    except (agent_profiles.AgentProfileError, ProfileError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _model_error(exc)) from exc


def _model_error(exc: Exception) -> str:
    if isinstance(exc, ProfileNotFoundError):
        return "modèle inconnu : choisissez un profil LLM de ce tenant"
    return str(exc)


@router.put("/agent-profiles/{profile_id}")
async def update_agent_profile(
    tenant_id: UUID, profile_id: UUID, body: AgentProfileSettings, membership: ManagePolicies,
    identity: IdentityDep, db: DbDep,
) -> AgentProfile:  # fmt: skip
    try:
        return await agent_profiles.update_agent_profile(
            db, tenant_id, Actor(type="user", id=identity.user_id), profile_id, body
        )
    except agent_profiles.AgentProfileNameTakenError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "un profil porte déjà ce nom") from exc
    except agent_profiles.AgentProfileNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "profil introuvable") from exc
    except (agent_profiles.AgentProfileError, ProfileError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _model_error(exc)) from exc


@router.delete("/agent-profiles/{profile_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent_profile(
    tenant_id: UUID, profile_id: UUID, membership: ManagePolicies, identity: IdentityDep,
    db: DbDep,
) -> Response:  # fmt: skip
    """Ses pipelines reviennent aux réglages du tenant."""
    try:
        await agent_profiles.delete_agent_profile(
            db, tenant_id, Actor(type="user", id=identity.user_id), profile_id
        )
    except agent_profiles.AgentProfileNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "profil introuvable") from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/pipelines/{pipeline_id}/agent-profile", status_code=status.HTTP_204_NO_CONTENT)
async def assign_agent_profile(
    tenant_id: UUID, pipeline_id: UUID, body: AgentProfileAssignment,
    membership: ManagePolicies, identity: IdentityDep, db: DbDep,
) -> Response:  # fmt: skip
    """Profil d'agent suivi par le pipeline ; `null` : réglages du tenant."""
    try:
        await agent_profiles.assign_agent_profile(
            db, tenant_id, Actor(type="user", id=identity.user_id), pipeline_id,
            body.agent_profile_id,
        )  # fmt: skip
    except agent_profiles.AgentProfileNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "pipeline ou profil introuvable") from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/agent", status_code=status.HTTP_204_NO_CONTENT)
async def set_agent_switch(
    tenant_id: UUID,
    body: AgentSwitch,
    membership: ManagePolicies,
    identity: IdentityDep,
    db: DbDep,
) -> Response:
    """Arrêt d'urgence de l'agent pour tout le tenant (F-27)."""
    await pipelines.set_tenant_agent_paused(
        db, tenant_id, Actor(type="user", id=identity.user_id), body.paused
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/incidents")
async def list_incidents(
    tenant_id: UUID,
    membership: ReadIncidents,
    identity: IdentityDep,
    db: DbDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[Incident]:
    return await detection.list_incidents(db, tenant_id, identity.user_id, limit=limit)


@router.get("/incidents/{incident_id}")
async def get_incident(
    tenant_id: UUID,
    incident_id: UUID,
    membership: ReadIncidents,
    identity: IdentityDep,
    db: DbDep,
) -> IncidentDetail:
    """Incident, dernier diagnostic (cause en clair, confiance, preuves) et correctifs proposés,
    avec leur diff."""
    incident = await detection.find_incident(db, tenant_id, identity.user_id, incident_id)
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "incident introuvable")
    return IncidentDetail(
        incident=incident,
        diagnosis=await diagnosis.latest_diagnosis(db, tenant_id, identity.user_id, incident_id),
        fixes=await list_fixes(db, tenant_id, identity.user_id, incident_id),
    )


@router.get("/incidents/{incident_id}/timeline")
async def get_incident_timeline(
    tenant_id: UUID,
    incident_id: UUID,
    membership: ReadIncidents,
    identity: IdentityDep,
    db: DbDep,
) -> list[TimelineEvent]:
    """Chronologie de l'incident : réception, diagnostic, chaque tentative de correctif, test en
    sandbox, Pull Request, décision humaine, relance du pipeline."""
    events = await detection.incident_timeline(db, tenant_id, identity.user_id, incident_id)
    if events is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "incident introuvable")
    return events


class IncidentSelection(BaseModel):
    incident_ids: list[UUID] = Field(min_length=1, max_length=detection.MAX_BULK_DELETE)


class BulkDeletion(BaseModel):
    deleted: list[UUID]
    # Incidents refusés et pourquoi (correctif en attente de décision, introuvable).
    refused: dict[UUID, str]


@router.post("/incidents/delete")
async def delete_incidents(
    tenant_id: UUID, body: IncidentSelection, membership: ManagePolicies,
    identity: RecentIdentityDep, db: DbDep,
) -> BulkDeletion:  # fmt: skip
    """Supprime une sélection d'incidents (administrateur, authentification récente). Ceux dont
    un correctif attend une décision ou sa vérification sont gardés, avec la raison."""
    deleted, refused = await detection.delete_incidents(
        db, tenant_id, Actor(type="user", id=identity.user_id), body.incident_ids
    )
    return BulkDeletion(deleted=deleted, refused=refused)


@router.delete("/incidents/{incident_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_incident(
    tenant_id: UUID, incident_id: UUID, membership: ManagePolicies,
    identity: RecentIdentityDep, db: DbDep,
) -> Response:  # fmt: skip
    """Supprime un incident (administrateur, authentification récente). Refusé tant qu'un
    correctif attend une décision ou sa vérification. Le journal d'audit garde la trace."""
    try:
        await detection.delete_incident(
            db, tenant_id, Actor(type="user", id=identity.user_id), incident_id
        )
    except detection.IncidentControlError as exc:
        code = status.HTTP_404_NOT_FOUND if "introuvable" in str(exc) else status.HTTP_409_CONFLICT
        raise HTTPException(code, str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/incidents/{incident_id}/pause")
async def pause_incident(
    tenant_id: UUID, incident_id: UUID, membership: RunDiagnostics, identity: IdentityDep,
    db: DbDep,
) -> Incident:  # fmt: skip
    """Met l'agent en pause sur cet incident seul, jusqu'à sa relance."""
    try:
        return await detection.control_agent(
            db, tenant_id, Actor(type="user", id=identity.user_id), incident_id, paused=True
        )
    except detection.IncidentControlError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.post("/incidents/{incident_id}/relaunch")
async def relaunch_incident(
    tenant_id: UUID, incident_id: UUID, membership: RunDiagnostics, identity: IdentityDep,
    db: DbDep, request: Request,
) -> Incident:  # fmt: skip
    """Relance l'agent sur cet incident : lève la pause, efface la dernière panne notée et
    reprend la réparation là où elle s'était arrêtée."""
    try:
        incident = await detection.control_agent(
            db, tenant_id, Actor(type="user", id=identity.user_id), incident_id, paused=False
        )
    except detection.IncidentControlError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    publisher: EventPublisher = request.app.state.publisher
    await publisher.publish(
        INCIDENT_OPENED, {"tenant_id": str(tenant_id), "incident_id": str(incident_id)}
    )
    return incident


@router.get("/incidents/{incident_id}/lineage")
async def get_incident_lineage(
    tenant_id: UUID,
    incident_id: UUID,
    membership: ReadIncidents,
    identity: IdentityDep,
    db: DbDep,
) -> openlineage.Impact:
    """Impact en aval de la panne d'après la lignée OpenLineage reçue (F-31)."""
    incident = await detection.find_incident(db, tenant_id, identity.user_id, incident_id)
    if incident is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "incident introuvable")
    return await openlineage.downstream(db, tenant_id, incident.pipeline_id)


@router.get("/fixes/{fix_id}/report")
async def get_fix_report(
    tenant_id: UUID,
    fix_id: UUID,
    membership: ReadIncidents,
    identity: IdentityDep,
    db: DbDep,
) -> verify.TestReport:
    """Rapport de preuve du dernier test en sandbox : contrôles, entrées, sorties, métriques."""
    report = await verify.latest_report(db, tenant_id, identity.user_id, fix_id)
    if report is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "aucun rapport pour ce correctif")
    return report


@router.post("/pipelines/{pipeline_id}/bench", status_code=status.HTTP_202_ACCEPTED)
async def request_bench(
    tenant_id: UUID,
    pipeline_id: UUID,
    membership: RunDiagnostics,
    identity: IdentityDep,
    db: DbDep,
    request: Request,
) -> bench.BenchRunRecord:
    """Banc d'injection de pannes (F-36) sur ce pipeline de test : pannes injectées dans une
    copie de l'échantillon de sa source, jamais dans la source ; résultats en quelques minutes."""
    try:
        run = await bench.request_run(
            db, tenant_id, Actor(type="user", id=identity.user_id), pipeline_id
        )
    except bench.BenchBusyError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "un banc est déjà en cours sur ce pipeline"
        ) from exc
    publisher: EventPublisher = request.app.state.publisher
    await publisher.publish(BENCH_REQUESTED, {"tenant_id": str(tenant_id), "run_id": str(run.id)})
    return run


@router.get("/bench-runs")
async def list_bench_runs(
    tenant_id: UUID,
    membership: ReadIncidents,
    identity: IdentityDep,
    db: DbDep,
    pipeline_id: UUID | None = None,
) -> list[bench.BenchRunRecord]:
    return await bench.list_runs(db, tenant_id, identity.user_id, pipeline_id)
