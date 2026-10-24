"""Webhooks des hébergeurs Git : fusion ou fermeture des Pull Requests (GitHub) et des Merge
Requests (GitLab) de l'agent."""

import hashlib
import hmac
from typing import Any, Literal
from uuid import UUID

from autorepair_core.db import Connection, Database
from autorepair_core.git.connections import webhook_token_hash
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor
from autorepair_core.validation import record_decision

Handled = Literal[
    "approved", "rejected", "revert_merged", "ignored", "unknown_pull_request", "uninstalled"
]


def valid_signature(secret: str, body: bytes, header: str | None) -> bool:
    """En-tête `X-Hub-Signature-256` : HMAC-SHA256 du corps avec le secret du webhook."""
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


async def _decide(conn: Connection, fix_id: UUID, kind: str, merged: bool, login: str) -> Handled:
    """Décision commune aux deux hébergeurs, une fois le correctif retrouvé."""
    if kind == "revert":
        if merged:
            await audit.record(
                conn, Actor(type="system"), "fix.rollback_merged", "fix", fix_id, {"login": login}
            )
            return "revert_merged"
        return "ignored"
    if merged:
        await record_decision(conn, fix_id, "approved", channel="gitlab", actor_login=login)
        return "approved"
    await record_decision(
        conn,
        fix_id,
        "rejected",
        channel="gitlab",
        actor_login=login,
        comment=f"Merge Request fermée sans fusion par {login}.",
    )
    return "rejected"


async def handle_gitlab(
    db: Database, tenant_id: UUID, event: str, payload: dict[str, Any]
) -> tuple[Handled, UUID | None]:
    """Événement `Merge Request Hook` : fusion (approbation) ou fermeture (rejet) d'une Merge
    Request de l'agent dans un projet rattaché à un pipeline du tenant."""
    attributes = payload.get("object_attributes") or {}
    action = attributes.get("action")
    if event != "Merge Request Hook" or action not in {"merge", "close"}:
        return "ignored", None
    project = str((payload.get("project") or {}).get("path_with_namespace", ""))
    number, branch = int(attributes.get("iid", 0)), str(attributes.get("source_branch", ""))
    login = str((payload.get("user") or {}).get("username", "inconnu"))
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            """
            select f.id, case when f.pr_number = %(iid)s then 'fix' else 'revert' end as kind
            from app.fixes f
            join app.incidents i on i.id = f.incident_id
            join app.pipelines p on p.id = i.pipeline_id
            where p.git_provider = 'gitlab' and lower(p.repository) = lower(%(project)s)
              and ((f.pr_number = %(iid)s and f.branch = %(branch)s)
                   or f.revert_pr_number = %(iid)s)
            limit 1
            """,
            {"iid": number, "project": project, "branch": branch},
        )
        match = await cur.fetchone()
        if match is None:
            return "unknown_pull_request", None
        result = await _decide(conn, match["id"], match["kind"], action == "merge", login)
    return result, match["id"] if result == "approved" else None
