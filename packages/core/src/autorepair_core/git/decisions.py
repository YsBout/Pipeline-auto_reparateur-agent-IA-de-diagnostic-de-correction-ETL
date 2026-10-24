"""Approbation et rejet depuis l'interface (F-23) : la décision passe par la Pull Request
(GitHub) ou la Merge Request (GitLab) du correctif."""

from uuid import UUID

from autorepair_core.db import Database
from autorepair_core.git.hosting import GitHosting, GitNotConnectedError
from autorepair_core.pipelines import GitProvider
from autorepair_core.validation import (
    ApprovalOutcome,
    Channel,
    FixNotSubmittedError,
    ValidationError,
    record_approval,
    record_decision,
)


async def _pull_request(
    db: Database, tenant_id: UUID, user_id: UUID, fix_id: UUID
) -> tuple[GitProvider, str, int, str]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            """
            select f.status, f.pr_number, f.summary, p.repository, p.git_provider
            from app.fixes f
            join app.incidents i on i.id = f.incident_id
            join app.pipelines p on p.id = i.pipeline_id
            where f.id = %s
            """,
            (fix_id,),
        )
        fix = await cur.fetchone()
    if fix is None or fix["status"] != "submitted" or fix["pr_number"] is None:
        raise FixNotSubmittedError(fix_id)
    if not fix["repository"]:
        raise ValidationError("dépôt Git non connecté")
    return fix["git_provider"], str(fix["repository"]), int(fix["pr_number"]), str(fix["summary"])


async def approve(
    db: Database,
    hosting: GitHosting,
    tenant_id: UUID,
    user_id: UUID,
    fix_id: UUID,
    channel: Channel = "web",
) -> ApprovalOutcome:
    """Approuve le correctif. S'il exige deux validateurs (F-24) et que c'est la première
    approbation, elle est seulement enregistrée. Sinon la Pull Request est fusionnée, puis la
    décision enregistrée ; le webhook de fusion qui suit est sans effet."""
    provider, repository, number, summary = await _pull_request(db, tenant_id, user_id, fix_id)
    async with db.tenant(tenant_id, user_id) as conn:
        if await record_approval(conn, fix_id, user_id, channel) != "approved":
            return "awaiting_second_approval"
    try:
        await hosting.merge(tenant_id, provider, repository, number, f"fix(autorepair): {summary}")
    except GitNotConnectedError as exc:
        raise ValidationError(f"dépôt {exc} non connecté") from exc
    async with db.tenant(tenant_id, user_id) as conn:
        await record_decision(conn, fix_id, "approved", channel=channel, actor_id=user_id)
    return "approved"


async def reject(
    db: Database,
    hosting: GitHosting,
    tenant_id: UUID,
    user_id: UUID,
    fix_id: UUID,
    comment: str,
    channel: Channel = "web",
) -> None:
    if not comment.strip():
        raise ValidationError("un commentaire est obligatoire pour rejeter un correctif")
    provider, repository, number, _ = await _pull_request(db, tenant_id, user_id, fix_id)
    try:
        await hosting.close(
            tenant_id,
            provider,
            repository,
            number,
            f"Correctif rejeté depuis le pipeline auto-réparateur : {comment}",
        )
    except GitNotConnectedError as exc:
        raise ValidationError(f"dépôt {exc} non connecté") from exc
    async with db.tenant(tenant_id, user_id) as conn:
        await record_decision(
            conn, fix_id, "rejected", channel=channel, actor_id=user_id, comment=comment
        )
