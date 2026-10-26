"""Webhook de l'application GitHub : fusion ou fermeture des Pull Requests de l'agent,
désinstallation de l'application."""

import hashlib
import hmac
from typing import Any, Literal
from uuid import UUID

from autorepair_core.db import Database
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
