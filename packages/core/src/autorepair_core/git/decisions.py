"""Approbation et rejet depuis l'interface (F-23) : la décision passe par la Pull Request
GitHub du correctif. Un correctif soumis sans Pull Request (dépôt local, politique du tenant)
se décide dans l'interface seule : rien n'est fusionné ni fermé chez GitHub."""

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

PullRequestRef = tuple[GitProvider, str, int]


async def _pull_request(
    db: Database, tenant_id: UUID, user_id: UUID, fix_id: UUID
) -> tuple[PullRequestRef | None, str]:
    """La Pull Request du correctif soumis (None s'il n'en a pas) et son résumé."""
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
    if fix is None or fix["status"] != "submitted":
        raise FixNotSubmittedError(fix_id)
    if fix["pr_number"] is None:
        return None, str(fix["summary"])
    if not fix["repository"]:
        raise ValidationError("dépôt Git non connecté")
    pull = (fix["git_provider"], str(fix["repository"]), int(fix["pr_number"]))
    return pull, str(fix["summary"])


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
    pull, summary = await _pull_request(db, tenant_id, user_id, fix_id)
    async with db.tenant(tenant_id, user_id) as conn:
        if await record_approval(conn, fix_id, user_id, channel) != "approved":
            return "awaiting_second_approval"
    if pull is not None:
        provider, repository, number = pull
        try:
            await hosting.merge(
                tenant_id, provider, repository, number, f"fix(autorepair): {summary}"
            )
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
    pull, _ = await _pull_request(db, tenant_id, user_id, fix_id)
    if pull is not None:
        provider, repository, number = pull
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
