from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import Base64Bytes, BaseModel, Field, StringConstraints, model_validator

from autorepair_core.pipelines import Orchestrator
from autorepair_core.sandbox.job import (
    MAX_FILE_BYTES,
    MAX_SAMPLE_FILES,
    MAX_SAMPLE_ROWS,
    MAX_SAMPLE_TABLES,
    SampleTable,
)

MAX_LOGS_LENGTH = 512_000

IncidentStatus = Literal[
    "open", "diagnosed", "awaiting_validation", "verifying", "resolved", "rejected"
]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class PipelineRef(BaseModel):
    external_id: ShortText = Field(description="Identifiant du pipeline chez l'orchestrateur.")
    name: ShortText | None = None
    orchestrator: Orchestrator = "webhook"


class RunRef(BaseModel):
    external_id: ShortText = Field(description="Identifiant du run, unique par pipeline.")
    status: Literal["failed", "succeeded"] = "failed"
    task_id: ShortText | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class ErrorDetails(BaseModel):
    type: Annotated[str, StringConstraints(max_length=200)] | None = None
    message: Annotated[str, StringConstraints(max_length=20_000)] | None = None
    traceback: Annotated[str, StringConstraints(max_length=200_000)] | None = None


FileName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class FileSample(BaseModel):
    content: Base64Bytes = Field(
        description="Premiers octets du fichier, tels quels, encodés en base64 (1 Mo au plus)."
    )

    @model_validator(mode="after")
    def _bounded(self) -> "FileSample":
        if not 0 < len(self.content) <= MAX_FILE_BYTES:
            raise ValueError(f"échantillon de fichier limité à {MAX_FILE_BYTES} octets")
        return self


class RunEvent(BaseModel):
    """Événement poussé par l'orchestrateur ou par le webhook générique (F-05)."""

    pipeline: PipelineRef
    run: RunRef
    error: ErrorDetails | None = None
    logs: str | None = Field(
        default=None,
        description="Logs bruts ; seule la fin est conservée au-delà de 512 000 caractères.",
    )
    dataset: ShortText | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    samples: dict[str, SampleTable] = Field(
        default_factory=dict,
        max_length=MAX_SAMPLE_TABLES,
        description=(
            "Échantillon facultatif des tables lues par le run en échec (nom de table -> "
            "colonnes et lignes), pour tester le correctif en sandbox. 100 000 lignes au plus."
        ),
    )

    files: dict[FileName, FileSample] = Field(
        default_factory=dict,
        max_length=MAX_SAMPLE_FILES,
        description=(
            "Échantillon facultatif des fichiers lus par le run en échec (nom -> octets bruts), "
            "pour diagnostiquer et tester un correctif d'encodage. 5 fichiers au plus."
        ),
    )

    @model_validator(mode="after")
    def _bounded_samples(self) -> "RunEvent":
        if sum(len(t.rows) for t in self.samples.values()) > MAX_SAMPLE_ROWS:
            raise ValueError(f"échantillon limité à {MAX_SAMPLE_ROWS} lignes au total")
        return self


class IngestResult(BaseModel):
    run_id: UUID
    pipeline_id: UUID
    incident_id: UUID | None
    incident_created: bool
    duplicate_run: bool
    # Vérification des correctifs appliqués (F-25).
    resolved_incidents: list[UUID] = Field(default_factory=list)
    rollback_fixes: list[UUID] = Field(default_factory=list)


class Incident(BaseModel):
    id: UUID
    pipeline_id: UUID
    status: IncidentStatus
    error_type: str | None
    error_message: str
    traceback: str | None
    task_id: str | None
    dataset: str | None
    category: str | None
    occurrences: int
    created_at: datetime
    updated_at: datetime
    # L'agent a passé la main à un humain : tentatives épuisées, ou budget de l'incident.
    escalated_at: datetime | None = None
    escalation_reason: Literal["attempts", "tokens", "duration"] | None = None
    # Panne de l'agent en cours de réparation (étape, message masqué), effacée à la reprise.
    agent_error: str | None = None
    agent_error_step: str | None = None
    agent_error_at: datetime | None = None
    # Arrêt définitif (action humaine puis relance) plutôt que panne passagère retentée.
    agent_error_final: bool = False
    # Agent mis en pause sur cet incident depuis sa page ; None : l'agent travaille.
    agent_paused_at: datetime | None = None


class TimelineEvent(BaseModel):
    """Un événement de la vie d'un incident, tiré du journal d'audit."""

    at: datetime
    action: str
    actor_type: str
    fix_id: UUID | None = None
    data: dict[str, Any] = Field(default_factory=dict)
