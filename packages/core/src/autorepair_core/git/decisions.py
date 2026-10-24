"""Approbation et rejet depuis l'interface (F-23) : la décision passe par la Pull Request."""

from uuid import UUID

from autorepair_core.db import Database
from autorepair_core.git.connections import installation_id
from autorepair_core.git.github import GitHubApp
from autorepair_core.validation import (
    Channel,
    FixNotSubmittedError,
    ValidationError,
    record_decision,
)


async def _pull_request(
    db: Database, tenant_id: UUID, user_id: UUID, fix_id: UUID
) -> tuple[int, str, int, str]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            """
            select f.status, f.pr_number, f.summary, p.repository
            from app.fixes f
            join app.incidents i on i.id = f.incident_id
            join app.pipelines p on p.id = i.pipeline_id
            where f.id = %s
            """,
            (fix_id,),
        )
        fix = await cur.fetchone()
        installation = await installation_id(conn)
    if fix is None or fix["status"] != "submitted" or fix["pr_number"] is None:
        raise FixNotSubmittedError(fix_id)
    if installation is None or not fix["repository"]:
        raise ValidationError("dépôt GitHub non connecté")
    return installation, str(fix["repository"]), int(fix["pr_number"]), str(fix["summary"])


async def approve(
    db: Database,
    github: GitHubApp,
    tenant_id: UUID,
    user_id: UUID,
    fix_id: UUID,
    channel: Channel = "web",
) -> None:
    """Fusionne la Pull Request, puis enregistre l'approbation. Le webhook de fusion qui suit
    est sans effet : la décision existe déjà."""
    installation, repository, number, summary = await _pull_request(db, tenant_id, user_id, fix_id)
    token = await github.repository_token(installation, repository)
    await github.merge_pull_request(token, repository, number, f"fix(autorepair): {summary}")
    async with db.tenant(tenant_id, user_id) as conn:
        await record_decision(conn, fix_id, "approved", channel=channel, actor_id=user_id)


async def reject(
    db: Database,
    github: GitHubApp,
    tenant_id: UUID,
    user_id: UUID,
    fix_id: UUID,
    comment: str,
    channel: Channel = "web",
) -> None:
    if not comment.strip():
        raise ValidationError("un commentaire est obligatoire pour rejeter un correctif")
    installation, repository, number, _ = await _pull_request(db, tenant_id, user_id, fix_id)
    token = await github.repository_token(installation, repository)
    await github.close_pull_request(
        token,
        repository,
        number,
        f"Correctif rejeté depuis le pipeline auto-réparateur : {comment}",
    )
    async with db.tenant(tenant_id, user_id) as conn:
        await record_decision(
            conn, fix_id, "rejected", channel=channel, actor_id=user_id, comment=comment
        )
