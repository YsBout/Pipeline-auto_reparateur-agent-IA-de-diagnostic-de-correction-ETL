"""Faux Bitbucket Cloud pour les tests : suffisamment fidèle pour exercer le vrai client."""

import json
from typing import Any
from urllib.parse import parse_qsl, unquote

import httpx

API = "https://api.bitbucket.org/2.0"


class FakeBitbucket:
    def __init__(self, files: dict[str, str], *, token: str) -> None:
        self.files = files
        self.token = token
        self.commits: list[list[tuple[str, str]]] = []
        self.pull_requests: list[dict[str, Any]] = []
        self.merged: list[dict[str, Any]] = []
        self.comments: list[str] = []
        self.declined: list[int] = []
        self.hostile_next = False

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _listing(self, start: int) -> dict[str, Any]:
        entries: list[dict[str, Any]] = [
            {"type": "commit_directory", "path": "models"},
            {"type": "commit_file", "path": ".env", "size": 10},
            {"type": "commit_file", "path": "logo.png", "size": 10},
        ] + [
            {"type": "commit_file", "path": path, "size": len(content)}
            for path, content in self.files.items()
        ]
        page = entries[start : start + 2]
        result: dict[str, Any] = {"values": page}
        if start + 2 < len(entries):
            host = "https://evil.test/2.0" if self.hostile_next else API
            result["next"] = f"{host}/repositories/acme/shop/src/base-sha/?page={start + 2}"
        return result

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("authorization") != f"Bearer {self.token}":
            return httpx.Response(401)
        path = unquote(request.url.raw_path.decode().split("?")[0]).removeprefix("/2.0")
        method = request.method
        repo = "/repositories/acme/shop"
        if (method, path) == ("GET", "/repositories/acme"):
            return httpx.Response(200, json={"values": [{"full_name": "acme/shop"}]})
        if (method, path) == ("GET", "/repositories/vide"):
            return httpx.Response(200, json={"values": []})
        if (method, path) == ("GET", repo):
            return httpx.Response(200, json={"mainbranch": {"name": "main"}})
        if (method, path) == ("GET", f"{repo}/refs/branches/main"):
            return httpx.Response(200, json={"target": {"hash": "base-sha"}})
        if (method, path) == ("GET", f"{repo}/src/base-sha/"):
            return httpx.Response(200, json=self._listing(int(request.url.params.get("page", 0))))
        if method == "GET" and path.startswith(f"{repo}/src/base-sha/"):
            name = path.removeprefix(f"{repo}/src/base-sha/")
            return httpx.Response(200, content=self.files[name].encode())
        if (method, path) == ("POST", f"{repo}/src"):
            self.commits.append(parse_qsl(request.content.decode(), keep_blank_values=True))
            return httpx.Response(201)
        if (method, path) == ("POST", f"{repo}/pullrequests"):
            self.pull_requests.append(json.loads(request.content))
            number = 4 + len(self.pull_requests)
            href = f"https://bitbucket.org/acme/shop/pull-requests/{number}"
            return httpx.Response(201, json={"id": number, "links": {"html": {"href": href}}})
        if method == "POST" and path.endswith("/merge"):
            self.merged.append({"id": int(path.split("/")[-2]), **json.loads(request.content)})
            return httpx.Response(200, json={})
        if method == "POST" and path.endswith("/comments"):
            self.comments.append(json.loads(request.content)["content"]["raw"])
            return httpx.Response(201, json={})
        if method == "POST" and path.endswith("/decline"):
            self.declined.append(int(path.split("/")[-2]))
            return httpx.Response(200, json={})
        return httpx.Response(404)
