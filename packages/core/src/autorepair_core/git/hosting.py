"""Hébergeurs Git d'un tenant (F-06) : GitHub par son application, GitLab et Bitbucket par
jeton d'accès limité à un projet, un groupe ou un espace de travail. Chaque pipeline désigne le
sien ; l'agent lit le dépôt, ouvre la Pull Request (ou Merge Request) et applique la décision
humaine chez le bon hébergeur.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any, Protocol
from uuid import UUID

from autorepair_core.db import Database
from autorepair_core.fixes.workspace import FileChange, Workspace
from autorepair_core.git.bitbucket import BitbucketClient
from autorepair_core.git.connections import GitHubWorkspaces, installation_id
from autorepair_core.git.github import GitHubApp, PullRequest
from autorepair_core.git.gitlab import GitLabClient
from autorepair_core.pipelines import GitProvider, Pipeline
from autorepair_core.secrets import SecretNotFoundError, SecretStore

GitLabFactory = Callable[[str, str], GitLabClient]
BitbucketFactory = Callable[[str], BitbucketClient]


class TokenHost(Protocol):
    """Hébergeur joint par un jeton du coffre (GitLab, Bitbucket) : mêmes opérations."""

    async def close(self) -> None: ...
    async def workspace(self, repository: str) -> Workspace: ...
    async def branch_head(self, repository: str, branch: str) -> str: ...
    async def open_pull_request(
        self,
        repository: str,
        *,
        base_branch: str,
        base_revision: str,
        branch: str,
        changes: list[FileChange],
        commit_message: str,
        title: str,
        body: str,
        deletions: list[str] | None = None,
    ) -> PullRequest: ...
    async def merge_pull_request(self, repository: str, number: int, title: str) -> None: ...
    async def close_pull_request(self, repository: str, number: int, comment: str) -> None: ...


_NAMES = {"gitlab": "GitLab", "bitbucket": "Bitbucket"}


class GitNotConnectedError(Exception):
    pass


class GitHosting:
    """Fournisseur d'espace de travail (`load`) et de soumission (`open`) pour l'agent, et
    exécution des décisions prises dans l'interface (`merge`, `close`)."""

    def __init__(
        self,
        db: Database,
        github: GitHubApp | None,
        secrets: SecretStore | None,
        gitlab: GitLabFactory = GitLabClient,
        bitbucket: BitbucketFactory = BitbucketClient,
    ) -> None:
        self._db = db
        self._github = github
        self._secrets = secrets
        self._gitlab = gitlab
        self._bitbucket = bitbucket

    @asynccontextmanager
    async def _token_host(
        self, tenant_id: UUID, provider: GitProvider
    ) -> AsyncIterator[TokenHost | None]:
        async with self._db.tenant(tenant_id) as conn:
            cur = await conn.execute(
                "select base_url, secret_name from app.git_connections where provider = %s",
                (provider,),
            )
            row = await cur.fetchone()
        token = None
        if row is not None and self._secrets is not None:
            try:
                token = await self._secrets.get(tenant_id, row["secret_name"])
            except SecretNotFoundError:
                token = None
        if row is None or not token:
            yield None
            return
        client: TokenHost = (
            self._gitlab(row["base_url"], token) if provider == "gitlab" else self._bitbucket(token)
        )
        try:
            yield client
        finally:
            await client.close()

    async def _github_token(self, tenant_id: UUID, repository: str) -> str | None:
        if self._github is None:
            return None
        async with self._db.tenant(tenant_id) as conn:
            installation = await installation_id(conn)
        if installation is None:
            return None
        return await self._github.repository_token(installation, repository)

    async def load(self, tenant_id: UUID, pipeline: Pipeline) -> Workspace | None:
        if not pipeline.repository:
            return None
        if pipeline.git_provider != "github":
            async with self._token_host(tenant_id, pipeline.git_provider) as host:
                return None if host is None else await host.workspace(pipeline.repository)
        if self._github is None:
            return None
        return await GitHubWorkspaces(self._db, self._github).load(tenant_id, pipeline)

    async def open(
        self,
        tenant_id: UUID,
        repository: str,
        request: dict[str, Any],
        provider: GitProvider = "github",
    ) -> PullRequest | None:
        if provider != "github":
            async with self._token_host(tenant_id, provider) as host:
                if host is None:
                    return None
                if request.get("base_revision") is None:
                    # Retour arrière : depuis l'état actuel de la branche, correctif fusionné.
                    request = {
                        **request,
                        "base_revision": await host.branch_head(repository, request["base_branch"]),
                    }
                return await host.open_pull_request(repository, **request)
        if self._github is None:
            return None
        token = await self._github_token(tenant_id, repository)
        if token is None:
            return None
        if request.get("base_revision") is None:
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
        if provider != "github":
            async with self._token_host(tenant_id, provider) as host:
                if host is None:
                    raise GitNotConnectedError(_NAMES[provider])
                await host.merge_pull_request(repository, number, title)
                return
        token = await self._github_token(tenant_id, repository)
        if token is None or self._github is None:
            raise GitNotConnectedError("GitHub")
        await self._github.merge_pull_request(token, repository, number, title)

    async def close(
        self, tenant_id: UUID, provider: GitProvider, repository: str, number: int, comment: str
    ) -> None:
        if provider != "github":
            async with self._token_host(tenant_id, provider) as host:
                if host is None:
                    raise GitNotConnectedError(_NAMES[provider])
                await host.close_pull_request(repository, number, comment)
                return
        token = await self._github_token(tenant_id, repository)
        if token is None or self._github is None:
            raise GitNotConnectedError("GitHub")
        await self._github.close_pull_request(token, repository, number, comment)
