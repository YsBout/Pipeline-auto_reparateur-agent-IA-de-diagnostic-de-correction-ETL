"""Webhooks des hébergeurs Git : fusion ou fermeture des Pull Requests (GitHub, Bitbucket) et
des Merge Requests (GitLab) de l'agent."""

import hashlib
import hmac
from typing import Any, Literal
from uuid import UUID

from autorepair_core.db import Connection, Database
from autorepair_core.git.connections import BITBUCKET_WEBHOOK_ENTRY, webhook_token_hash
from autorepair_core.pipelines import GitProvider
from autorepair_core.secrets import SecretNotFoundError, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor
from autorepair_core.validation import record_decision

Handled = Literal[
    "approved", "rejected", "revert_merged", "ignored", "unknown_pull_request", "uninstalled"
]


def valid_signature(secret: str, body: bytes, header: str | None) -> bool:
    """En-tête `X-Hub-Signature-256` (GitHub) ou `X-Hub-Signature` (Bitbucket) : HMAC-SHA256
    du corps avec le secret du webhook."""
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


async def handle(db: Database, event: str, payload: dict[str, Any]) -> Handled:
    result, _ = await handle_with_fix(db, event, payload)
    return result


async def handle_with_fix(
    db: Database, event: str, payload: dict[str, Any]
) -> tuple[Handled, tuple[UUID, UUID] | None]:
    """Comme `handle`, avec le tenant et le correctif concernés (pour la relance)."""
    if event == "installation" and payload.get("action") == "deleted":
        async with db.anonymous() as conn:
            await conn.execute(
                "select app.forget_github_installation(%s)", (int(payload["installation"]["id"]),)
            )
        return "uninstalled", None
    if event != "pull_request" or payload.get("action") != "closed":
        return "ignored", None

    pull = payload["pull_request"]
    async with db.anonymous() as conn:
        cur = await conn.execute(
            "select * from app.fix_for_pull_request(%s, %s, %s, %s)",
            (
                int(payload["installation"]["id"]),
                str(payload["repository"]["full_name"]),
                int(pull["number"]),
                str(pull["head"]["ref"]),
            ),
        )
        match = await cur.fetchone()
    if match is None:
        return "unknown_pull_request", None

    login = str((pull.get("merged_by") or payload.get("sender") or {}).get("login", "inconnu"))
    async with db.tenant(match["tenant_id"]) as conn:
        if match["kind"] == "revert":
            if pull.get("merged"):
                await audit.record(
                    conn,
                    Actor(type="system"),
                    "fix.rollback_merged",
                    "fix",
                    match["fix_id"],
                    {"login": login},
                )
                return "revert_merged", None
            return "ignored", None
        if pull.get("merged"):
            await record_decision(
                conn, match["fix_id"], "approved", channel="github", actor_login=login
            )
            return "approved", (match["tenant_id"], match["fix_id"])
        await record_decision(
            conn,
            match["fix_id"],
            "rejected",
            channel="github",
            actor_login=login,
            comment=f"Pull Request fermée sans fusion par {login}.",
        )
        return "rejected", None


async def gitlab_tenant(db: Database, token: str | None) -> UUID | None:
    """Tenant dont le webhook GitLab porte ce secret (`X-Gitlab-Token`), ou None."""
    if not token or len(token) > 200:
        return None
    async with db.anonymous() as conn:
        cur = await conn.execute(
            "select app.gitlab_tenant_for_token(%s) as tenant_id", (webhook_token_hash(token),)
        )
        row = await cur.fetchone()
    return None if row is None else row["tenant_id"]


async def bitbucket_signed(
    db: Database, secrets: SecretStore, tenant_id: UUID, body: bytes, signature: str | None
) -> bool:
    """Webhook Bitbucket du tenant de l'adresse : connexion présente et corps signé
    (`X-Hub-Signature`, HMAC-SHA256) avec le secret de ce tenant."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute("select 1 from app.git_connections where provider = 'bitbucket'")
        connected = await cur.fetchone() is not None
    if not connected:
        return False
    try:
        secret = await secrets.get(tenant_id, BITBUCKET_WEBHOOK_ENTRY)
    except SecretNotFoundError:
        return False
    return valid_signature(secret, body, signature)


_REQUEST_NAMES = {"gitlab": "Merge Request", "bitbucket": "Pull Request"}


async def _decide(
    conn: Connection, fix_id: UUID, kind: str, merged: bool, login: str, provider: GitProvider
) -> Handled:
    """Décision commune aux hébergeurs à jeton, une fois le correctif retrouvé."""
    if kind == "revert":
        if merged:
            await audit.record(
                conn, Actor(type="system"), "fix.rollback_merged", "fix", fix_id, {"login": login}
            )
            return "revert_merged"
        return "ignored"
    if merged:
        await record_decision(conn, fix_id, "approved", channel=provider, actor_login=login)
        return "approved"
    await record_decision(
        conn,
        fix_id,
        "rejected",
        channel=provider,
        actor_login=login,
        comment=f"{_REQUEST_NAMES[provider]} fermée sans fusion par {login}.",
    )
    return "rejected"


async def _token_host_decision(
    db: Database,
    tenant_id: UUID,
    provider: GitProvider,
    *,
    repository: str,
    number: int,
    branch: str,
    merged: bool,
    login: str,
) -> tuple[Handled, UUID | None]:
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            """
            select f.id, case when f.pr_number = %(number)s then 'fix' else 'revert' end as kind
            from app.fixes f
            join app.incidents i on i.id = f.incident_id
            join app.pipelines p on p.id = i.pipeline_id
            where p.git_provider = %(provider)s and lower(p.repository) = lower(%(repository)s)
              and ((f.pr_number = %(number)s and f.branch = %(branch)s)
                   or f.revert_pr_number = %(number)s)
            limit 1
            """,
            {"number": number, "repository": repository, "branch": branch, "provider": provider},
        )
        match = await cur.fetchone()
        if match is None:
            return "unknown_pull_request", None
        result = await _decide(conn, match["id"], match["kind"], merged, login, provider)
    return result, match["id"] if result == "approved" else None


async def handle_gitlab(
    db: Database, tenant_id: UUID, event: str, payload: dict[str, Any]
) -> tuple[Handled, UUID | None]:
    """Événement `Merge Request Hook` : fusion (approbation) ou fermeture (rejet) d'une Merge
    Request de l'agent dans un projet rattaché à un pipeline du tenant."""
    attributes = payload.get("object_attributes") or {}
    action = attributes.get("action")
    if event != "Merge Request Hook" or action not in {"merge", "close"}:
        return "ignored", None
    return await _token_host_decision(
        db,
        tenant_id,
        "gitlab",
        repository=str((payload.get("project") or {}).get("path_with_namespace", "")),
        number=int(attributes.get("iid", 0)),
        branch=str(attributes.get("source_branch", "")),
        merged=action == "merge",
        login=str((payload.get("user") or {}).get("username", "inconnu")),
    )


async def handle_bitbucket(
    db: Database, tenant_id: UUID, event: str, payload: dict[str, Any]
) -> tuple[Handled, UUID | None]:
    """Événements `pullrequest:fulfilled` (fusion, approbation) et `pullrequest:rejected`
    (refus, rejet) d'une Pull Request de l'agent dans un dépôt rattaché à un pipeline."""
    if event not in {"pullrequest:fulfilled", "pullrequest:rejected"}:
        return "ignored", None
    pull = payload.get("pullrequest") or {}
    actor = payload.get("actor") or {}
    return await _token_host_decision(
        db,
        tenant_id,
        "bitbucket",
        repository=str((payload.get("repository") or {}).get("full_name", "")),
        number=int(pull.get("id", 0)),
        branch=str(((pull.get("source") or {}).get("branch") or {}).get("name", "")),
        merged=event == "pullrequest:fulfilled",
        login=str(actor.get("nickname") or actor.get("display_name") or "inconnu"),
    )
