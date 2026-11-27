"""Vérification des dépôts des pipelines (F-06) : l'agent peut-il lire chaque dépôt ?

La vérification passe par le même fournisseur d'espace de travail que l'agent (App GitHub,
dossiers locaux en développement) : ce qu'elle dit lisible, l'agent le lit. Rien n'est écrit,
ni dans le dépôt, ni dans le journal d'audit.
"""

import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel

from autorepair_core.config import Settings
from autorepair_core.db import Database
from autorepair_core.fixes.repository import (
    DevRouting,
    LocalDirectories,
    NoRepository,
    WorkspaceProvider,
    why_missing,
)
from autorepair_core.git.github import GitHubApp
from autorepair_core.git.hosting import GitHosting
from autorepair_core.pipelines import list_pipelines

# Au-delà, un dépôt est signalé lent : l'agent le relit à chaque incident.
SLOW_MS = 10_000


def workspace_provider(
    db: Database, settings: Settings, github: GitHubApp | None
) -> tuple[WorkspaceProvider, GitHosting | None]:
    """Dépôts lus par l'agent : l'App GitHub, et en développement des dossiers locaux."""
    hosting = GitHosting(db, github) if github is not None else None
    workspaces: WorkspaceProvider = hosting or NoRepository()
    if settings.dev_workspaces_dir and not settings.is_production:
        local = LocalDirectories(Path(settings.dev_workspaces_dir))
        workspaces = DevRouting(local, hosting) if hosting is not None else local
    return workspaces, hosting


class RepositoryCheck(BaseModel):
    pipeline_id: UUID
    pipeline_name: str
    repository: str
    ok: bool
    # Motif d'échec, en termes que l'on peut corriger ; None si le dépôt est lisible.
    error: str | None = None
    branch: str | None = None
    revision: str | None = None
    files: int = 0
    # Modèles dbt (fichiers SQL sous models/) : sans eux, l'agent n'a rien à corriger.
    models: int = 0
    duration_ms: int
    checked_at: datetime


async def check_repositories(
    db: Database,
    tenant_id: UUID,
    user_id: UUID,
    workspaces: WorkspaceProvider,
    pipeline_id: UUID | None = None,
) -> list[RepositoryCheck]:
    """Lit le dépôt de chaque pipeline (ou d'un seul) comme le ferait l'agent."""
    checks: list[RepositoryCheck] = []
    for pipeline in await list_pipelines(db, tenant_id, user_id):
        if not pipeline.repository or (pipeline_id and pipeline.id != pipeline_id):
            continue
        started = time.monotonic()
        error: str | None = None
        workspace = None
        try:
            workspace = await workspaces.load(tenant_id, pipeline)
        except Exception as exc:  # GitHub injoignable, dépôt fermé à l'App, archive trop lourde…
            error = str(exc) or type(exc).__name__
        if workspace is None and error is None:
            error = await why_missing(workspaces, tenant_id, pipeline)
        paths = list(workspace.paths()) if workspace is not None else []
        checks.append(
            RepositoryCheck(
                pipeline_id=pipeline.id,
                pipeline_name=pipeline.name,
                repository=pipeline.repository,
                ok=workspace is not None,
                error=error,
                branch=workspace.branch if workspace else None,
                revision=workspace.revision[:12] if workspace and workspace.revision else None,
                files=len(paths),
                models=sum(1 for p in paths if p.endswith(".sql") and "models/" in f"/{p}"),
                duration_ms=round((time.monotonic() - started) * 1000),
                checked_at=datetime.now(UTC),
            )
        )
    return checks
