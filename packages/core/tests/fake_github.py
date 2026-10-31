"""Faux GitHub pour les tests : suffisamment fidèle pour exercer le vrai client."""

import io
import json
import tarfile
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


def private_key_pem() -> str:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def tarball(files: dict[str, str | bytes], root: str = "acme-shop-abc123") -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path, content in files.items():
            data = content.encode() if isinstance(content, str) else content
            info = tarfile.TarInfo(f"{root}/{path}")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class FakeGitHub:
    def __init__(self, files: dict[str, str | bytes], *, installation_id: int = 42) -> None:
        self.files = files
        self.installation_id = installation_id
        self.user_installations = [installation_id]
        self.token_requests: list[dict[str, Any]] = []
        self.trees: list[dict[str, Any]] = []
        self.commits: list[dict[str, Any]] = []
        self.refs: list[dict[str, Any]] = []
        self.pulls: list[dict[str, Any]] = []
        self.merges: list[dict[str, Any]] = []
        self.comments: list[dict[str, Any]] = []
        self.closed: list[int] = []
        self.public_key: Any = None
        self.head_moved = False
        # Dépôts ouverts à l'installation, noms exacts : GitHub refuse un autre nom (422).
        self.repositories = ["shop"]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        is_json = request.headers.get("content-type", "").startswith("application/json")
        body = json.loads(request.content) if request.content and is_json else {}
        auth = request.headers.get("authorization", "")

        if path == "/login/oauth/access_token":
            ok = b"code=bon-code" in request.content
            return httpx.Response(
                200, json={"access_token": "user-token"} if ok else {"error": "bad"}
            )
        if path == "/user/installations":
            return httpx.Response(
                200, json={"installations": [{"id": i} for i in self.user_installations]}
            )
        if path.startswith("/app/"):
            token = auth.removeprefix("Bearer ")
            claims = jwt.decode(token, options={"verify_signature": False})
            assert claims["iss"] == "123"
        if path == f"/app/installations/{self.installation_id}":
            return httpx.Response(
                200, json={"id": self.installation_id, "account": {"login": "acme"}}
            )
        if path == f"/app/installations/{self.installation_id}/access_tokens":
            self.token_requests.append(body)
            if "repositories" not in body:
                return httpx.Response(201, json={"token": "list-token"})
            if any(name not in self.repositories for name in body["repositories"]):
                return httpx.Response(422, json={"message": "not accessible"})
            return httpx.Response(201, json={"token": "repo-token"})
        if path.startswith("/app/installations/"):
            return httpx.Response(404, json={})

        if path == "/installation/repositories":
            assert auth == "Bearer list-token"
            return httpx.Response(
                200, json={"repositories": [{"name": name} for name in self.repositories]}
            )
        assert auth == "Bearer repo-token", f"jeton inattendu pour {path}"
        if path == "/repos/acme/shop":
            return httpx.Response(200, json={"default_branch": "main"})
        if path == "/repos/acme/shop/git/ref/heads/main":
            head = "merged-sha" if self.merges or self.head_moved else "base-sha"
            return httpx.Response(200, json={"object": {"sha": head}})
        if path == "/repos/acme/shop/tarball/base-sha":
            return httpx.Response(200, content=tarball(self.files))
        if path == "/repos/acme/shop/git/commits/base-sha":
            return httpx.Response(200, json={"tree": {"sha": "base-tree"}})
        if path == "/repos/acme/shop/git/trees" and method == "POST":
            self.trees.append(body)
            return httpx.Response(201, json={"sha": "new-tree"})
        if path == "/repos/acme/shop/git/commits" and method == "POST":
            self.commits.append(body)
            return httpx.Response(201, json={"sha": "new-commit"})
        if path == "/repos/acme/shop/git/refs" and method == "POST":
            self.refs.append(body)
            return httpx.Response(201, json={})
        if path == "/repos/acme/shop/pulls" and method == "POST":
            self.pulls.append(body)
            number = 6 + len(self.pulls)
            return httpx.Response(
                201,
                json={"number": number, "html_url": f"https://github.com/acme/shop/pull/{number}"},
            )
        if path.endswith("/merge") and method == "PUT":
            self.merges.append({"path": path, **body})
            return httpx.Response(200, json={"merged": True})
        if "/issues/" in path and path.endswith("/comments") and method == "POST":
            self.comments.append({"path": path, **body})
            return httpx.Response(201, json={})
        if path.startswith("/repos/acme/shop/pulls/") and method == "PATCH":
            self.closed.append(int(path.rsplit("/", 1)[1]))
            return httpx.Response(200, json={})
        if path == "/repos/acme/shop/git/commits/merged-sha":
            return httpx.Response(200, json={"tree": {"sha": "merged-tree"}})
        return httpx.Response(404, json={"message": f"non simulé : {method} {path}"})
