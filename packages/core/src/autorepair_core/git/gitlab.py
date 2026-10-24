"""Client GitLab (gitlab.com ou instance auto-hébergée), par jeton d'accès de projet ou de groupe.

Un tel jeton appartient à un compte robot qui n'a de droits que sur son projet ou son groupe :
c'est l'équivalent GitLab d'une application installée sur le seul dépôt choisi (F-06). Un
jeton personnel, qui porte tous les droits d'un humain, est refusé. Comme sur GitHub, les
correctifs sont livrés sur une branche dédiée et une Merge Request ; la branche par défaut
n'est jamais modifiée.
"""

import re
from typing import Any
from urllib.parse import quote

import httpx

from autorepair_core.fixes.workspace import FileChange, Workspace
from autorepair_core.git.github import MAX_ARCHIVE_BYTES, PullRequest, read_tarball

# Chemin complet du projet : groupe(s)/projet, comme dans son URL.
_PROJECT = re.compile(r"^[A-Za-z0-9_.-]{1,255}(?:/[A-Za-z0-9_.-]{1,255}){1,20}$")
_BASE_URL = re.compile(r"^https://[^/?#]+$")


class GitLabError(Exception):
    pass


def check_project(path: str) -> str:
    """Identifiant d'API du projet (chemin encodé)."""
    if not _PROJECT.match(path) or any(p in {".", ".."} for p in path.split("/")):
        raise GitLabError(f"projet GitLab invalide : {path}")
    return quote(path, safe="")


def check_base_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if not _BASE_URL.match(url):
        raise GitLabError("adresse GitLab invalide : https://hôte attendu")
    return url


class GitLabClient:
    def __init__(
        self, base_url: str, token: str, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        # Aucune redirection suivie : le jeton ne part jamais vers un autre hôte.
        self._http = httpx.AsyncClient(
            base_url=f"{check_base_url(base_url)}/api/v4",
            transport=transport,
            timeout=30,
            headers={"PRIVATE-TOKEN": token},
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._http.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise GitLabError(f"GitLab injoignable : {type(exc).__name__}") from exc
        if response.status_code >= 400:
            raise GitLabError(f"GitLab {method} {url.split('?')[0]} : {response.status_code}")
        return response

    async def bot_account(self) -> str:
        """Nom du compte robot du jeton ; refuse un jeton personnel."""
        user = (await self._request("GET", "/user")).json()
        if not user.get("bot"):
            raise GitLabError(
                "jeton personnel refusé : utilisez un jeton d'accès de projet ou de groupe"
            )
        return str(user["username"])

    async def workspace(self, project: str) -> Workspace:
        """Copie de la branche par défaut, lue en une requête via l'archive du projet."""
        pid = check_project(project)
        branch = str((await self._request("GET", f"/projects/{pid}")).json()["default_branch"])
        revision = await self.branch_head(project, branch)
        archive = await self._request(
            "GET", f"/projects/{pid}/repository/archive.tar.gz", params={"sha": revision}
        )
        if len(archive.content) > MAX_ARCHIVE_BYTES:
            raise GitLabError("dépôt trop volumineux pour être analysé")
        return Workspace(read_tarball(archive.content), branch=branch, revision=revision)

    async def branch_head(self, project: str, branch: str) -> str:
        pid = check_project(project)
        response = await self._request(
            "GET", f"/projects/{pid}/repository/branches/{quote(branch, safe='')}"
        )
        return str(response.json()["commit"]["id"])

    async def open_pull_request(
        self,
        project: str,
        *,
        base_branch: str,
        base_revision: str,
        branch: str,
        changes: list[FileChange],
        commit_message: str,
        title: str,
        body: str,
        deletions: list[str] | None = None,
    ) -> PullRequest:
        """Branche partant de `base_revision`, un commit, puis Merge Request."""
        pid = check_project(project)
        await self._request(
            "POST",
            f"/projects/{pid}/repository/branches",
            params={"branch": branch, "ref": base_revision},
        )
        actions = [
            {
                "action": "create" if c.before is None else "update",
                "file_path": c.path,
                "content": c.after,
            }
            for c in changes
        ] + [{"action": "delete", "file_path": path} for path in deletions or []]
        await self._request(
            "POST",
            f"/projects/{pid}/repository/commits",
            json={"branch": branch, "commit_message": commit_message, "actions": actions},
        )
        merge_request = await self._request(
            "POST",
            f"/projects/{pid}/merge_requests",
            json={
                "source_branch": branch,
                "target_branch": base_branch,
                "title": title,
                "description": body,
                "remove_source_branch": True,
            },
        )
        data = merge_request.json()
        return PullRequest(number=int(data["iid"]), url=str(data["web_url"]), branch=branch)

    async def merge_pull_request(self, project: str, number: int, title: str) -> None:
        pid = check_project(project)
        await self._request(
            "PUT",
            f"/projects/{pid}/merge_requests/{number}/merge",
            json={"squash": True, "squash_commit_message": title},
        )

    async def close_pull_request(self, project: str, number: int, comment: str) -> None:
        """Rejet : le motif est laissé en commentaire, puis la Merge Request est fermée."""
        pid = check_project(project)
        await self._request(
            "POST", f"/projects/{pid}/merge_requests/{number}/notes", json={"body": comment}
        )
        await self._request(
            "PUT", f"/projects/{pid}/merge_requests/{number}", json={"state_event": "close"}
        )
