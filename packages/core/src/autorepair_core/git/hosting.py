"""Hébergement Git d'un tenant (F-06) : GitHub, par son application installée sur les seuls
dépôts des pipelines. L'agent lit le dépôt, ouvre la Pull Request et applique la décision
humaine prise dans l'interface.
"""

from typing import Any
from uuid import UUID

from autorepair_core.db import Database
from autorepair_core.fixes.repository import NO_GITHUB_APP, NO_REPOSITORY
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.git.connections import GitHubWorkspaces, installation_id
from autorepair_core.git.github import GitHubApp, PullRequest
from autorepair_core.pipelines import GitProvider, Pipeline


class GitNotConnectedError(Exception):
    pass


class GitHosting:
    """Fournisseur d'espace de travail (`load`) et de soumission (`open`) pour l'agent, et
    exécution des décisions prises dans l'interface (`merge`, `close`)."""

    def __init__(self, db: Database, github: GitHubApp | None) -> None:
        self._db = db
        self._github = github

    async def _github_token(self, tenant_id: UUID, repository: str) -> str | None:
        if self._github is None:
            return None
        async with self._db.tenant(tenant_id) as conn:
            installation = await installation_id(conn)
        if installation is None:
            return None
        return await self._github.repository_token(installation, repository)

    async def load(self, tenant_id: UUID, pipeline: Pipeline) -> Workspace | None:
        if not pipeline.repository or self._github is None:
            return None
        return await GitHubWorkspaces(self._db, self._github).load(tenant_id, pipeline)

    async def why_missing(self, tenant_id: UUID, pipeline: Pipeline) -> str:
        if self._github is None and pipeline.repository:
            return NO_GITHUB_APP.format(repository=pipeline.repository)
        if self._github is None:
            return NO_REPOSITORY
        return await GitHubWorkspaces(self._db, self._github).why_missing(tenant_id, pipeline)

    async def open(
        self,
        tenant_id: UUID,
        repository: str,
        request: dict[str, Any],
        provider: GitProvider = "github",
    ) -> PullRequest | None:
        if self._github is None:
            return None
        token = await self._github_token(tenant_id, repository)
        if token is None:
            return None
        if request.get("base_revision") is None:
            # Retour arrière : depuis l'état actuel de la branche, correctif fusionné.
            request = {
                **request,
                "base_revision": await self._github.branch_head(
                    token, repository, request["base_branch"]
                ),
            }
        return await self._github.open_pull_request(token, repository, **request)

    async def merge(
        self, tenant_id: UUID, provider: GitProvider, repository: str, number: int, title: str
    ) -> None:
        token = await self._github_token(tenant_id, repository)
        if token is None or self._github is None:
            raise GitNotConnectedError("GitHub")
        await self._github.merge_pull_request(token, repository, number, title)

    async def close(
        self, tenant_id: UUID, provider: GitProvider, repository: str, number: int, comment: str
    ) -> None:
        token = await self._github_token(tenant_id, repository)
        if token is None or self._github is None:
            raise GitNotConnectedError("GitHub")
        await self._github.close_pull_request(token, repository, number, comment)
