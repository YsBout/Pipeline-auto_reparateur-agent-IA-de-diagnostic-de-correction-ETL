"""Client Bitbucket Cloud, par jeton d'accès de dépôt, de projet ou d'espace de travail.

Un tel jeton appartient à un compte robot dont les droits s'arrêtent à son périmètre : c'est
l'équivalent Bitbucket d'une application installée sur le seul dépôt choisi (F-06). Il
s'emploie en `Bearer` ; un mot de passe d'application, lié à un compte humain, ne s'emploie
qu'en authentification basique et n'est donc pas accepté. Comme ailleurs, les correctifs sont
livrés sur une branche dédiée et une Pull Request ; la branche principale n'est jamais
modifiée.
"""

import re
from typing import Any
from urllib.parse import quote, urlencode

import httpx

from autorepair_core.fixes.repository import MAX_FILE_BYTES, MAX_FILES, TEXT_SUFFIXES
from autorepair_core.fixes.workspace import FileChange, Workspace
from autorepair_core.git.github import PullRequest

API_URL = "https://api.bitbucket.org/2.0"
# Espace de travail/dépôt, comme dans l'adresse du dépôt.
_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
_WORKSPACE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
# Requêtes de lecture d'un dépôt : listage paginé, puis un fichier par requête.
MAX_LISTING_PAGES = 50


class BitbucketError(Exception):
    pass


def check_repository(full_name: str) -> str:
    if not _REPOSITORY.match(full_name) or any(p in {".", ".."} for p in full_name.split("/")):
        raise BitbucketError(f"dépôt Bitbucket invalide : {full_name}")
    return full_name


def check_workspace(name: str) -> str:
    name = name.strip()
    if not _WORKSPACE.match(name) or name in {".", ".."}:
        raise BitbucketError(f"espace de travail Bitbucket invalide : {name}")
    return name


def _readable(path: str, size: int) -> bool:
    parts = path.split("/")
    return (
        size <= MAX_FILE_BYTES
        and path.endswith(TEXT_SUFFIXES)
        and not any(p in {"", ".", ".."} or p.startswith(".") for p in parts)
    )


class BitbucketClient:
    def __init__(
        self,
        token: str,
        transport: httpx.AsyncBaseTransport | None = None,
        api_url: str = API_URL,
    ) -> None:
        # Aucune redirection suivie : le jeton ne part jamais vers un autre hôte.
        self._http = httpx.AsyncClient(
            base_url=api_url,
            transport=transport,
            timeout=30,
            headers={"Authorization": f"Bearer {token}"},
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._http.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise BitbucketError(f"Bitbucket injoignable : {type(exc).__name__}") from exc
        if response.status_code >= 400:
            raise BitbucketError(f"Bitbucket {method} {url.split('?')[0]} : {response.status_code}")
        return response

    async def check_access(self, workspace: str) -> str:
        """Vérifie que le jeton ouvre au moins un dépôt de l'espace de travail ; renvoie le nom
        affiché de la connexion."""
        workspace = check_workspace(workspace)
        listing = await self._request(
            "GET", f"/repositories/{workspace}", params={"pagelen": 1, "role": "member"}
        )
        if not listing.json().get("values"):
            raise BitbucketError("ce jeton n'ouvre aucun dépôt de cet espace de travail")
        return workspace

    async def workspace(self, repository: str) -> Workspace:
        """Copie de la branche principale : fichiers texte de la révision, lus un à un."""
        check_repository(repository)
        info = (await self._request("GET", f"/repositories/{repository}")).json()
        branch = str((info.get("mainbranch") or {}).get("name") or "main")
        revision = await self.branch_head(repository, branch)
        paths: list[str] = []
        url: str | None = f"/repositories/{repository}/src/{revision}/"
        params: dict[str, Any] | None = {"max_depth": 20, "pagelen": 100}
        for _ in range(MAX_LISTING_PAGES):
            if url is None or len(paths) >= MAX_FILES:
                break
            page = (await self._request("GET", url, params=params)).json()
            paths += [
                str(entry["path"])
                for entry in page.get("values", [])
                if entry.get("type") == "commit_file"
                and _readable(str(entry["path"]), int(entry.get("size", 0)))
            ]
            url, params = self._next_page(page.get("next")), None
        files: dict[str, str] = {}
        for path in paths[:MAX_FILES]:
            raw = await self._request(
                "GET", f"/repositories/{repository}/src/{revision}/{quote(path)}"
            )
            files[path] = raw.content.decode("utf-8", errors="replace")
        return Workspace(files, branch=branch, revision=revision)

    def _next_page(self, following: object) -> str | None:
        """Page suivante, adresse complète fournie par Bitbucket : acceptée seulement sur l'hôte
        de l'API, pour que le jeton ne parte jamais ailleurs."""
        if not following:
            return None
        base = str(self._http.base_url).rstrip("/")
        if not str(following).startswith(f"{base}/"):
            raise BitbucketError("pagination Bitbucket hors de l'API refusée")
        return str(following).removeprefix(base)

    async def branch_head(self, repository: str, branch: str) -> str:
        check_repository(repository)
        response = await self._request(
            "GET", f"/repositories/{repository}/refs/branches/{quote(branch, safe='')}"
        )
        return str(response.json()["target"]["hash"])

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
    ) -> PullRequest:
        """Un commit sur une nouvelle branche partant de `base_revision`, puis Pull Request."""
        check_repository(repository)
        form: list[tuple[str, str]] = [
            ("message", commit_message),
            ("branch", branch),
            ("parents", base_revision),
        ]
        form += [(c.path, c.after) for c in changes]
        form += [("files", path) for path in deletions or []]
        # Formulaire encodé à la main : la clé `files` (suppressions) peut se répéter.
        await self._request(
            "POST",
            f"/repositories/{repository}/src",
            content=urlencode(form).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        response = await self._request(
            "POST",
            f"/repositories/{repository}/pullrequests",
            json={
                "title": title,
                "description": body,
                "source": {"branch": {"name": branch}},
                "destination": {"branch": {"name": base_branch}},
                "close_source_branch": True,
            },
        )
        data = response.json()
        return PullRequest(
            number=int(data["id"]), url=str(data["links"]["html"]["href"]), branch=branch
        )

    async def merge_pull_request(self, repository: str, number: int, title: str) -> None:
        check_repository(repository)
        await self._request(
            "POST",
            f"/repositories/{repository}/pullrequests/{number}/merge",
            json={"merge_strategy": "squash", "message": title, "close_source_branch": True},
        )

    async def close_pull_request(self, repository: str, number: int, comment: str) -> None:
        """Rejet : le motif est laissé en commentaire, puis la Pull Request est refusée."""
        check_repository(repository)
        await self._request(
            "POST",
            f"/repositories/{repository}/pullrequests/{number}/comments",
            json={"content": {"raw": comment}},
        )
        await self._request("POST", f"/repositories/{repository}/pullrequests/{number}/decline")
