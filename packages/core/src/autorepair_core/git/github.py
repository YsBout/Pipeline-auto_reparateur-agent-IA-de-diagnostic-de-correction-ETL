"""Client de l'application GitHub.

L'application n'agit jamais avec plus que nécessaire : chaque jeton d'installation est limité
au seul dépôt du pipeline, avec les permissions contenu et Pull Requests. Les correctifs sont
livrés sur une branche dédiée et une Pull Request ; la branche par défaut n'est jamais modifiée.
"""

import io
import re
import tarfile
import time
from dataclasses import dataclass
from typing import Any

import httpx
import jwt

from autorepair_core.config import Settings
from autorepair_core.fixes.repository import MAX_FILE_BYTES, MAX_FILES, TEXT_SUFFIXES
from autorepair_core.fixes.workspace import FileChange, Workspace

MAX_ARCHIVE_BYTES = 50_000_000
_REPOSITORY = re.compile(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$")


class GitHubError(Exception):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Installation:
    id: int
    account_login: str


@dataclass(frozen=True)
class PullRequest:
    number: int
    url: str
    branch: str


def check_repository(full_name: str) -> tuple[str, str]:
    if not _REPOSITORY.match(full_name) or ".." in full_name:
        raise GitHubError(f"dépôt GitHub invalide : {full_name}")
    owner, name = full_name.split("/")
    return owner, name


class GitHubApp:
    def __init__(
        self,
        *,
        app_id: str,
        private_key: str,
        client_id: str | None = None,
        client_secret: str | None = None,
        api_url: str = "https://api.github.com",
        web_url: str = "https://github.com",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._app_id = app_id
        self._private_key = private_key
        self._client_id = client_id
        self._client_secret = client_secret
        self._web_url = web_url.rstrip("/")
        self._http = httpx.AsyncClient(
            base_url=api_url.rstrip("/"),
            transport=transport,
            timeout=30,
            follow_redirects=True,
            headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"},
        )

    async def close(self) -> None:
        await self._http.aclose()

    # Authentification ------------------------------------------------------------------

    def _app_jwt(self) -> str:
        now = int(time.time())
        claims = {"iat": now - 60, "exp": now + 540, "iss": self._app_id}
        return jwt.encode(claims, self._private_key, algorithm="RS256")

    async def _request(self, method: str, url: str, *, token: str, **kwargs: Any) -> httpx.Response:
        response = await self._http.request(
            method, url, headers={"Authorization": f"Bearer {token}"}, **kwargs
        )
        if response.is_error:
            raise GitHubError(
                f"GitHub {method} {url} : {response.status_code}", response.status_code
            )
        return response

    async def installation(self, installation_id: int) -> Installation:
        response = await self._request(
            "GET", f"/app/installations/{installation_id}", token=self._app_jwt()
        )
        body = response.json()
        return Installation(id=int(body["id"]), account_login=str(body["account"]["login"]))

    async def repository_token(self, installation_id: int, repository: str) -> str:
        """Jeton d'une heure, limité à ce seul dépôt. GitHub refuse (422) un nom qui ne
        correspond à aucun dépôt de l'installation, casse comprise : le nom exact est alors
        cherché parmi les dépôts de l'installation, sinon l'erreur dit lesquels sont ouverts."""
        _, name = check_repository(repository)
        try:
            return await self._scoped_token(installation_id, name)
        except GitHubError as exc:
            if exc.status != 422:
                raise
        names = await self.installation_repositories(installation_id)
        exact = next((n for n in names if n.lower() == name.lower()), None)
        if exact is None:
            raise GitHubError(
                f"l'App GitHub n'est pas installée sur le dépôt « {repository} » : "
                f"installez-la sur ce dépôt (dépôts accessibles : {', '.join(names) or 'aucun'})"
            )
        return await self._scoped_token(installation_id, exact)

    async def _scoped_token(self, installation_id: int, name: str) -> str:
        response = await self._request(
            "POST",
            f"/app/installations/{installation_id}/access_tokens",
            token=self._app_jwt(),
            json={
                "repositories": [name],
                "permissions": {"contents": "write", "pull_requests": "write"},
            },
        )
        return str(response.json()["token"])

    async def installation_repositories(self, installation_id: int) -> list[str]:
        """Noms des dépôts ouverts à l'installation, lus avec un jeton en lecture seule."""
        response = await self._request(
            "POST",
            f"/app/installations/{installation_id}/access_tokens",
            token=self._app_jwt(),
            json={"permissions": {"metadata": "read"}},
        )
        token = str(response.json()["token"])
        listed = await self._request(
            "GET", "/installation/repositories", token=token, params={"per_page": 100}
        )
        return [str(r["name"]) for r in listed.json().get("repositories", [])]

    async def user_can_access_installation(self, code: str, installation_id: int) -> bool:
        """Échange le code OAuth reçu à l'installation et vérifie que l'utilisateur GitHub
        a bien accès à cette installation : sans cela, un tenant pourrait s'attribuer
        l'installation d'un autre client."""
        if not self._client_id or not self._client_secret:
            raise GitHubError("identifiants OAuth de l'application GitHub manquants")
        exchange = await self._http.post(
            f"{self._web_url}/login/oauth/access_token",
            data={"client_id": self._client_id, "client_secret": self._client_secret, "code": code},
            headers={"Accept": "application/json"},
        )
        user_token = exchange.json().get("access_token") if exchange.is_success else None
        if not user_token:
            return False
        response = await self._request("GET", "/user/installations", token=user_token)
        return any(int(i["id"]) == installation_id for i in response.json()["installations"])

    # Lecture du dépôt ------------------------------------------------------------------

    async def workspace(self, token: str, repository: str) -> Workspace:
        """Copie de la branche par défaut, lue en une requête via l'archive du dépôt."""
        check_repository(repository)
        repo = (await self._request("GET", f"/repos/{repository}", token=token)).json()
        branch = str(repo["default_branch"])
        ref = await self._request("GET", f"/repos/{repository}/git/ref/heads/{branch}", token=token)
        revision = str(ref.json()["object"]["sha"])
        archive = await self._request("GET", f"/repos/{repository}/tarball/{revision}", token=token)
        if len(archive.content) > MAX_ARCHIVE_BYTES:
            raise GitHubError("dépôt trop volumineux pour être analysé")
        return Workspace(read_tarball(archive.content), branch=branch, revision=revision)

    # Livraison -------------------------------------------------------------------------

    async def open_pull_request(
        self,
        token: str,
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
        """Commit sur une nouvelle branche partant de `base_revision`, puis Pull Request."""
        check_repository(repository)
        base = (
            await self._request(
                "GET", f"/repos/{repository}/git/commits/{base_revision}", token=token
            )
        ).json()
        tree = await self._request(
            "POST",
            f"/repos/{repository}/git/trees",
            token=token,
            json={
                "base_tree": base["tree"]["sha"],
                "tree": [
                    *(
                        {"path": c.path, "mode": "100644", "type": "blob", "content": c.after}
                        for c in changes
                    ),
                    # Une entrée sans contenu (sha nul) supprime le fichier.
                    *(
                        {"path": path, "mode": "100644", "type": "blob", "sha": None}
                        for path in deletions or []
                    ),
                ],
            },
        )
        commit = await self._request(
            "POST",
            f"/repos/{repository}/git/commits",
            token=token,
            json={
                "message": commit_message,
                "tree": tree.json()["sha"],
                "parents": [base_revision],
            },
        )
        await self._request(
            "POST",
            f"/repos/{repository}/git/refs",
            token=token,
            json={"ref": f"refs/heads/{branch}", "sha": commit.json()["sha"]},
        )
        pull = await self._request(
            "POST",
            f"/repos/{repository}/pulls",
            token=token,
            json={
                "title": title,
                "head": branch,
                "base": base_branch,
                "body": body,
                "draft": False,
            },
        )
        data = pull.json()
        return PullRequest(number=int(data["number"]), url=str(data["html_url"]), branch=branch)

    async def branch_head(self, token: str, repository: str, branch: str) -> str:
        check_repository(repository)
        ref = await self._request("GET", f"/repos/{repository}/git/ref/heads/{branch}", token=token)
        return str(ref.json()["object"]["sha"])

    async def merge_pull_request(
        self, token: str, repository: str, number: int, title: str
    ) -> None:
        """Fusion après approbation dans l'interface (F-25)."""
        check_repository(repository)
        await self._request(
            "PUT",
            f"/repos/{repository}/pulls/{number}/merge",
            token=token,
            json={"merge_method": "squash", "commit_title": title},
        )

    async def close_pull_request(
        self, token: str, repository: str, number: int, comment: str
    ) -> None:
        """Rejet depuis l'interface : le motif est laissé en commentaire, puis la PR est fermée."""
        check_repository(repository)
        await self._request(
            "POST",
            f"/repos/{repository}/issues/{number}/comments",
            token=token,
            json={"body": comment},
        )
        await self._request(
            "PATCH", f"/repos/{repository}/pulls/{number}", token=token, json={"state": "closed"}
        )


def read_tarball(content: bytes) -> dict[str, str]:
    """Fichiers texte de l'archive ; liens, fichiers cachés et gros fichiers ignorés."""
    files: dict[str, str] = {}
    with tarfile.open(fileobj=io.BytesIO(content), mode="r:gz") as archive:
        for member in archive:
            if len(files) >= MAX_FILES:
                break
            if not member.isfile() or member.size > MAX_FILE_BYTES:
                continue
            # Le premier segment est le dossier racine ajouté par GitHub.
            parts = member.name.split("/")[1:]
            if not parts or any(p in {"", ".", ".."} or p.startswith(".") for p in parts):
                continue
            path = "/".join(parts)
            if not path.endswith(TEXT_SUFFIXES):
                continue
            extracted = archive.extractfile(member)
            if extracted is not None:
                files[path] = extracted.read().decode("utf-8", errors="replace")
    return files


def github_app_from_settings(settings: Settings) -> GitHubApp | None:
    """Application GitHub configurée, ou None tant qu'elle ne l'est pas."""
    if not settings.github_app_id or settings.github_app_private_key is None:
        return None
    return GitHubApp(
        app_id=settings.github_app_id,
        private_key=settings.github_app_private_key.get_secret_value(),
        client_id=settings.github_client_id,
        client_secret=(
            settings.github_client_secret.get_secret_value()
            if settings.github_client_secret
            else None
        ),
        api_url=settings.github_api_url,
        web_url=settings.github_url,
    )
