"""Accès en lecture seule au dépôt Git d'un pipeline.

En production, l'application GitHub (F-06) fournit la copie de travail. En développement, un
dossier local peut s'y substituer, et les deux coexistent : un dépôt `organisation/dépôt` est
lu sur GitHub, un nom simple désigne un sous-dossier local (la démonstration).
"""

from pathlib import Path
from typing import Protocol
from uuid import UUID

from autorepair_core.fixes.workspace import Workspace
from autorepair_core.pipelines import Pipeline

TEXT_SUFFIXES = (".sql", ".py", ".yml", ".yaml", ".json", ".toml", ".cfg", ".md")
MAX_FILE_BYTES = 512_000
MAX_FILES = 2_000


class WorkspaceProvider(Protocol):
    async def load(self, tenant_id: UUID, pipeline: Pipeline) -> Workspace | None: ...


NO_REPOSITORY = "aucun dépôt renseigné sur le pipeline (Intégrations > Affectation aux pipelines)"
NO_GITHUB_APP = (
    "« {repository} » est un dépôt GitHub, mais l'App GitHub n'est pas configurée pour "
    "l'agent : GITHUB_APP_ID et GITHUB_APP_PRIVATE_KEY dans .env, puis relancer les services"
)


async def why_missing(provider: object, tenant_id: UUID, pipeline: Pipeline) -> str:
    """Pourquoi le dépôt du pipeline n'a pas pu être lu, en termes que l'on peut corriger."""
    explain = getattr(provider, "why_missing", None)
    if explain is not None:
        return str(await explain(tenant_id, pipeline))
    return (
        NO_REPOSITORY if not pipeline.repository else f"dépôt « {pipeline.repository} » illisible"
    )


class NoRepository:
    async def load(self, tenant_id: UUID, pipeline: Pipeline) -> Workspace | None:
        return None

    async def why_missing(self, tenant_id: UUID, pipeline: Pipeline) -> str:
        if not pipeline.repository:
            return NO_REPOSITORY
        return NO_GITHUB_APP.format(repository=pipeline.repository)


class LocalDirectories:
    """Développement : `repository` désigne un sous-dossier de `root`."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    async def load(self, tenant_id: UUID, pipeline: Pipeline) -> Workspace | None:
        if not pipeline.repository:
            return None
        base = (self._root / pipeline.repository).resolve()
        if not base.is_relative_to(self._root) or not base.is_dir():
            return None
        files: dict[str, str] = {}
        for path in sorted(base.rglob("*")):
            if len(files) >= MAX_FILES:
                break
            if (
                path.is_file()
                and path.suffix in TEXT_SUFFIXES
                and not any(part.startswith(".") for part in path.relative_to(base).parts)
                and path.stat().st_size <= MAX_FILE_BYTES
            ):
                files[path.relative_to(base).as_posix()] = path.read_text(errors="replace")
        return Workspace(files)

    async def why_missing(self, tenant_id: UUID, pipeline: Pipeline) -> str:
        if not pipeline.repository:
            return NO_REPOSITORY
        if "/" in pipeline.repository:
            # Lu ici faute d'App GitHub : le dépôt hébergé n'est pas accessible.
            return NO_GITHUB_APP.format(repository=pipeline.repository)
        return f"dossier local « {pipeline.repository} » introuvable dans {self._root}"


class DevRouting:
    """Développement : dossier local pour un nom simple, GitHub pour `organisation/dépôt`."""

    def __init__(self, local: WorkspaceProvider, hosted: WorkspaceProvider) -> None:
        self._local = local
        self._hosted = hosted

    async def load(self, tenant_id: UUID, pipeline: Pipeline) -> Workspace | None:
        if pipeline.repository and "/" in pipeline.repository:
            return await self._hosted.load(tenant_id, pipeline)
        return await self._local.load(tenant_id, pipeline)

    async def why_missing(self, tenant_id: UUID, pipeline: Pipeline) -> str:
        hosted = pipeline.repository and "/" in pipeline.repository
        return await why_missing(self._hosted if hosted else self._local, tenant_id, pipeline)
