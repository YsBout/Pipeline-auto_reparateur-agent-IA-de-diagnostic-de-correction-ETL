"""Rattachement de GitHub à un tenant (F-06) : installation de l'application GitHub, vérifiée
par OAuth ; lecture des dépôts pour l'agent."""

import base64
import hashlib
import hmac
import time
from datetime import datetime
from urllib.parse import urlencode
from uuid import UUID

from pydantic import BaseModel

from autorepair_core.db import Connection, Database
from autorepair_core.fixes.repository import NO_REPOSITORY
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.git.github import GitHubApp, GitHubError
from autorepair_core.pipelines import GitProvider, Pipeline
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

STATE_TTL_SECONDS = 900


class InstallationRejectedError(Exception):
    """Retour d'installation refusé : `state` invalide ou installation inaccessible."""


def sign_state(secret: str, tenant_id: UUID, user_id: UUID, now: float | None = None) -> str:
    expires = int((now or time.time()) + STATE_TTL_SECONDS)
    payload = f"{tenant_id}.{user_id}.{expires}"
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload.encode() + b"." + signature).decode().rstrip("=")


def verify_state(secret: str, state: str, user_id: UUID, now: float | None = None) -> UUID:
    """Tenant lié à ce `state`, s'il a été émis pour cet utilisateur et n'a pas expiré."""
    try:
        raw = base64.urlsafe_b64decode(state + "=" * (-len(state) % 4))
        tenant, user, expires, signature = raw.split(b".", 3)
        payload = b".".join([tenant, user, expires])
    except ValueError as exc:
        raise InstallationRejectedError("state illisible") from exc
    expected = hmac.new(secret.encode(), payload, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, signature):
        raise InstallationRejectedError("state non signé par la plateforme")
    if int(expires) < (now or time.time()):
        raise InstallationRejectedError("state expiré")
    if UUID(user.decode()) != user_id:
        raise InstallationRejectedError("state émis pour un autre utilisateur")
    return UUID(tenant.decode())


def install_url(web_url: str, app_slug: str, state: str) -> str:
    return f"{web_url.rstrip('/')}/apps/{app_slug}/installations/new?{urlencode({'state': state})}"


async def connect_installation(
    db: Database,
    github: GitHubApp,
    *,
    signing_secret: str,
    user_id: UUID,
    state: str,
    installation_id: int,
    code: str,
) -> UUID:
    tenant_id = verify_state(signing_secret, state, user_id)
    try:
        allowed = await github.user_can_access_installation(code, installation_id)
        installation = await github.installation(installation_id) if allowed else None
    except GitHubError as exc:
        raise InstallationRejectedError("vérification auprès de GitHub impossible") from exc
    if installation is None:
        raise InstallationRejectedError("installation inaccessible pour cet utilisateur GitHub")

    async with db.tenant(tenant_id, user_id) as conn:
        await conn.execute(
            """
            insert into app.git_connections
              (tenant_id, provider, installation_id, account_login, created_by)
            values (app.current_tenant_id(), 'github', %s, %s, %s)
            on conflict (tenant_id, provider) do update
              set installation_id = excluded.installation_id,
                  account_login = excluded.account_login,
                  created_by = excluded.created_by,
                  created_at = now()
            """,
            (installation.id, installation.account_login, user_id),
        )
        await audit.record(
            conn,
            Actor(type="user", id=user_id),
            "git.connected",
            "git_connection",
            "github",
            {"installation_id": installation.id, "account": installation.account_login},
        )
    return tenant_id


class GitConnection(BaseModel):
    provider: GitProvider
    account_login: str
    installation_id: int
    created_at: datetime
    # Dépôts ouverts à l'App, lus chez GitHub ; None si GitHub n'a pas pu être joint.
    repositories: list[str] | None = None


async def list_connections(
    db: Database, tenant_id: UUID, user_id: UUID, github: GitHubApp | None = None
) -> list[GitConnection]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select provider, account_login, installation_id, created_at "
            "from app.git_connections order by provider"
        )
        found = [GitConnection.model_validate(row) for row in await cur.fetchall()]
    for connection in found:
        if github is not None and connection.provider == "github":
            try:
                names = await github.installation_repositories(connection.installation_id)
            except GitHubError:
                continue
            connection.repositories = [f"{connection.account_login}/{name}" for name in names]
    return found


class GitConnectionNotFoundError(Exception):
    pass


async def disconnect(db: Database, tenant_id: UUID, actor: Actor, provider: GitProvider) -> None:
    """Détache l'installation du tenant : l'agent ne lit plus ni n'écrit dans ces dépôts.
    L'App reste installée chez GitHub tant que le client ne la désinstalle pas."""
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            "delete from app.git_connections where provider = %s returning installation_id",
            (provider,),
        )
        row = await cur.fetchone()
        if row is None:
            raise GitConnectionNotFoundError(provider)
        await audit.record(
            conn,
            actor,
            "git.disconnected",
            "git_connection",
            provider,
            {"installation_id": row["installation_id"]},
        )


async def installation_id(conn: Connection) -> int | None:
    cur = await conn.execute(
        "select installation_id from app.git_connections where provider = 'github'"
    )
    row = await cur.fetchone()
    return None if row is None else int(row["installation_id"])


class GitHubWorkspaces:
    """Fournisseur d'espace de travail de l'agent : dépôt du pipeline lu sur GitHub."""

    def __init__(self, db: Database, github: GitHubApp) -> None:
        self._db = db
        self._github = github

    async def load(self, tenant_id: UUID, pipeline: Pipeline) -> Workspace | None:
        if not pipeline.repository or pipeline.git_provider != "github":
            return None
        async with self._db.tenant(tenant_id) as conn:
            installation = await installation_id(conn)
        if installation is None:
            return None
        token = await self._github.repository_token(installation, pipeline.repository)
        return await self._github.workspace(token, pipeline.repository)

    async def why_missing(self, tenant_id: UUID, pipeline: Pipeline) -> str:
        if not pipeline.repository:
            return NO_REPOSITORY
        async with self._db.tenant(tenant_id) as conn:
            if await installation_id(conn) is None:
                return (
                    "GitHub n'est pas connecté à ce tenant : Intégrations > Dépôts Git, "
                    "« Connecter GitHub »"
                )
        return f"dépôt « {pipeline.repository} » illisible sur GitHub"
