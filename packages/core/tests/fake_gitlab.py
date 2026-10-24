"""Faux GitLab pour les tests : suffisamment fidèle pour exercer le vrai client."""

import json
from typing import Any
from urllib.parse import unquote

import httpx
from fake_github import tarball


class FakeGitLab:
    def __init__(self, files: dict[str, str | bytes], *, token: str, bot: bool = True) -> None:
        self.files = files
        self.token = token
        self.bot = bot
        self.branches: list[dict[str, str]] = []
        self.commits: list[dict[str, Any]] = []
        self.merge_requests: list[dict[str, Any]] = []
        self.merged: list[dict[str, Any]] = []
        self.notes: list[str] = []
        self.closed: list[int] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("private-token") != self.token:
            return httpx.Response(401)
        path = unquote(request.url.raw_path.decode().split("?")[0]).removeprefix("/api/v4")
        method = request.method
        body = json.loads(request.content) if request.content else {}
        project = "/projects/acme/shop"
        if (method, path) == ("GET", "/user"):
            return httpx.Response(200, json={"username": "project_42_bot", "bot": self.bot})
        if (method, path) == ("GET", project):
            return httpx.Response(200, json={"default_branch": "main"})
        if (method, path) == ("GET", f"{project}/repository/branches/main"):
            return httpx.Response(200, json={"commit": {"id": "base-sha"}})
        if (method, path) == ("GET", f"{project}/repository/archive.tar.gz"):
            assert request.url.params["sha"] == "base-sha"
            return httpx.Response(200, content=tarball(self.files, root="shop-base-sha"))
        if (method, path) == ("POST", f"{project}/repository/branches"):
            self.branches.append(dict(request.url.params))
            return httpx.Response(201, json={})
        if (method, path) == ("POST", f"{project}/repository/commits"):
            self.commits.append(body)
            return httpx.Response(201, json={"id": "new-sha"})
        if (method, path) == ("POST", f"{project}/merge_requests"):
            self.merge_requests.append(body)
            iid = 2 + len(self.merge_requests)
            return httpx.Response(
                201,
                json={
                    "iid": iid,
                    "web_url": f"https://gitlab.test/acme/shop/-/merge_requests/{iid}",
                },
            )
        if method == "PUT" and path.endswith("/merge"):
            self.merged.append({"iid": int(path.split("/")[-2]), **body})
            return httpx.Response(200, json={})
        if method == "POST" and path.endswith("/notes"):
            self.notes.append(body["body"])
            return httpx.Response(201, json={})
        if method == "PUT" and body.get("state_event") == "close":
            self.closed.append(int(path.split("/")[-1]))
            return httpx.Response(200, json={})
        return httpx.Response(404)
