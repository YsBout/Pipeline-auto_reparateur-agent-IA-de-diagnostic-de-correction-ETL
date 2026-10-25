"""Rattachement d'un hébergeur Git à un tenant (F-06) : installation de l'application GitHub,
jeton d'accès de projet ou de groupe GitLab, ou jeton d'accès Bitbucket ; lecture des dépôts
GitHub pour l'agent."""

import base64
import hashlib
import hmac
import secrets as tokens
import time
from collections.abc import Callable
from datetime import datetime
from urllib.parse import urlencode
from uuid import UUID

from pydantic import BaseModel

from autorepair_core.db import Connection, Database
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.git.bitbucket import BitbucketClient, BitbucketError
from autorepair_core.git.github import GitHubApp, GitHubError
from autorepair_core.git.gitlab import GitLabClient, GitLabError, check_base_url
from autorepair_core.pipelines import GitProvider, Pipeline
from autorepair_core.secrets import SecretStore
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
    base_url: str | None
    created_at: datetime


class GitLabConnected(BaseModel):
    connection: GitConnection
    # Secret à saisir dans le webhook du projet ou du groupe GitLab ; affiché une seule fois.
    webhook_token: str


class BitbucketConnected(BaseModel):
    connection: GitConnection
    # Secret de signature à saisir dans le webhook Bitbucket ; affiché une seule fois.
    webhook_token: str


GITLAB_VAULT_ENTRY = "git.gitlab"
BITBUCKET_VAULT_ENTRY = "git.bitbucket"
BITBUCKET_WEBHOOK_ENTRY = "git.bitbucket.webhook"
VAULT_ENTRIES = {
    "gitlab": (GITLAB_VAULT_ENTRY,),
    "bitbucket": (BITBUCKET_VAULT_ENTRY, BITBUCKET_WEBHOOK_ENTRY),
}


def webhook_token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def list_connections(db: Database, tenant_id: UUID, user_id: UUID) -> list[GitConnection]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select provider, account_login, base_url, created_at from app.git_connections "
            "order by provider"
        )
        return [GitConnection.model_validate(row) for row in await cur.fetchall()]


async def connect_gitlab(
    db: Database,
    secrets: SecretStore,
    tenant_id: UUID,
    actor: Actor,
    *,
    base_url: str,
    token: str,
    gitlab: Callable[[str, str], GitLabClient] = GitLabClient,
) -> GitLabConnected:
    """Vérifie que le jeton est celui d'un compte robot de projet ou de groupe, le range au
    coffre et émet le secret du webhook. Remplace une connexion GitLab existante."""
    try:
        base_url = check_base_url(base_url)
        client = gitlab(base_url, token)
        try:
            account = await client.bot_account()
        finally:
            await client.close()
    except GitLabError as exc:
        raise InstallationRejectedError(str(exc)) from exc
    webhook_token = tokens.token_urlsafe(32)
    await secrets.put(tenant_id, actor, GITLAB_VAULT_ENTRY, token)
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            """
            insert into app.git_connections
              (tenant_id, provider, account_login, base_url, secret_name, webhook_token_hash,
               created_by)
            values (app.current_tenant_id(), 'gitlab', %s, %s, %s, %s, %s)
            on conflict (tenant_id, provider) do update
              set account_login = excluded.account_login, base_url = excluded.base_url,
                  secret_name = excluded.secret_name,
                  webhook_token_hash = excluded.webhook_token_hash,
                  created_by = excluded.created_by, created_at = now()
            returning provider, account_login, base_url, created_at
            """,
            (account, base_url, GITLAB_VAULT_ENTRY, webhook_token_hash(webhook_token), actor.id),
        )
        connection = GitConnection.model_validate(await cur.fetchone())
        await audit.record(
            conn, actor, "git.connected", "git_connection", "gitlab",
            {"account": account, "base_url": base_url},
        )  # fmt: skip
    return GitLabConnected(connection=connection, webhook_token=webhook_token)


async def connect_bitbucket(
    db: Database,
    secrets: SecretStore,
    tenant_id: UUID,
    actor: Actor,
    *,
    workspace: str,
    token: str,
    bitbucket: Callable[[str], BitbucketClient] = BitbucketClient,
) -> BitbucketConnected:
    """Vérifie que le jeton d'accès ouvre un dépôt de l'espace de travail, le range au coffre
    avec le secret de signature des webhooks, émis ici. Remplace une connexion existante."""
    try:
        client = bitbucket(token)
        try:
            account = await client.check_access(workspace)
        finally:
            await client.close()
    except BitbucketError as exc:
        raise InstallationRejectedError(str(exc)) from exc
    webhook_token = tokens.token_urlsafe(32)
    await secrets.put(tenant_id, actor, BITBUCKET_VAULT_ENTRY, token)
    await secrets.put(tenant_id, actor, BITBUCKET_WEBHOOK_ENTRY, webhook_token)
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            """
            insert into app.git_connections
              (tenant_id, provider, account_login, secret_name, created_by)
            values (app.current_tenant_id(), 'bitbucket', %s, %s, %s)
            on conflict (tenant_id, provider) do update
              set account_login = excluded.account_login,
                  secret_name = excluded.secret_name,
                  created_by = excluded.created_by, created_at = now()
            returning provider, account_login, base_url, created_at
            """,
            (account, BITBUCKET_VAULT_ENTRY, actor.id),
        )
        connection = GitConnection.model_validate(await cur.fetchone())
        await audit.record(
            conn, actor, "git.connected", "git_connection", "bitbucket", {"account": account}
        )
    return BitbucketConnected(connection=connection, webhook_token=webhook_token)


async def disconnect_token_host(
    db: Database, secrets: SecretStore, tenant_id: UUID, actor: Actor, provider: GitProvider
) -> bool:
    """Retire la connexion GitLab ou Bitbucket et son jeton du coffre."""
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute("delete from app.git_connections where provider = %s", (provider,))
        if cur.rowcount == 0:
            return False
        await audit.record(conn, actor, "git.disconnected", "git_connection", provider)
    for entry in VAULT_ENTRIES[provider]:
        await secrets.delete(tenant_id, actor, entry)
    return True


async def disconnect_gitlab(
    db: Database, secrets: SecretStore, tenant_id: UUID, actor: Actor
) -> bool:
    return await disconnect_token_host(db, secrets, tenant_id, actor, "gitlab")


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
