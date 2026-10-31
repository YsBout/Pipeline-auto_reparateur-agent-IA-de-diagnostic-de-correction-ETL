"""Étapes 6 (évaluer le risque) et 7 (soumettre) : Pull Request et demande de validation.

Un correctif n'est soumis que s'il a passé ses tests en sandbox. Il n'est jamais appliqué :
la Pull Request attend la décision d'un humain (niveau d'autonomie 1, chapitre 4).
"""

from typing import Any, Literal, Protocol
from uuid import UUID

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from autorepair_core.administration import policy_for
from autorepair_core.agent.diagnosis import AGENT
from autorepair_core.db import Database
from autorepair_core.fixes.workspace import FileChange
from autorepair_core.git.connections import installation_id
from autorepair_core.git.github import GitHubApp, PullRequest
from autorepair_core.pipelines import GitProvider, agent_is_active
from autorepair_core.tenancy import audit

RiskLevel = Literal["low", "medium", "high"]
SubmitOutcome = Literal[
    "submitted",
    "not_tested",
    "already_handled",
    "agent_paused",
    "no_git_connection",
    "held_by_policy",
]

_CHECK_MARK = {True: "✅", False: "❌", None: "non évalué"}
_RISK_LABEL = {"low": "faible", "medium": "moyen", "high": "élevé"}
_CHECK_LABEL = {
    "reproduction": "Panne reproduite avant correctif",
    "corrected_model_runs": "Modèle corrigé exécuté sans erreur",
    "output_schema": "Schéma de sortie conforme",
    "no_regression": "Aucune régression sur les données saines",
    "no_row_lost": "Aucune ligne perdue",
    "not_null": "Plus aucune valeur nulle",
    "no_duplicate_rows": "Plus aucun doublon",
    "unique_key": "Clé unique en sortie",
    "within_bounds": "Valeurs dans les limites du type cible",
}


class Risk(BaseModel):
    confidence: float
    level: RiskLevel
    files: list[str]
    new_files: list[str]
    reasons: list[str]
    # Rayon d'impact en aval (F-17) : modèles dépendants, exposures dbt, lignes de
    # l'échantillon dont la sortie change (écartées ou en quarantaine).
    downstream_models: list[str] = []
    exposures: list[dict[str, Any]] = []
    sample_rows: dict[str, int] | None = None


# Au-delà, le rayon d'impact suffit à classer le correctif à risque élevé.
HIGH_IMPACT_EXPOSURES = 3
HIGH_IMPACT_MODELS = 10


def _sample_rows(outputs: dict[str, Any] | None) -> dict[str, int] | None:
    counts = {
        name: int(result["row_count"])
        for name, result in (outputs or {}).items()
        if isinstance(result, dict) and result.get("ok") and "row_count" in result
    }
    return counts if "before" in counts and "after" in counts else None


def assess_risk(
    *,
    diagnosis_confidence: float,
    fix_confidence: float,
    checks: list[dict[str, Any]],
    changes: list[dict[str, Any]],
    impact: dict[str, Any] | None = None,
    outputs: dict[str, Any] | None = None,
) -> Risk:
    """Étape 6 : confiance, fichiers touchés et rayon d'impact en aval lu dans le projet dbt
    (F-17). Un tableau de bord en aval rend le correctif au moins « moyen » ; beaucoup de
    dépendants le rendent « élevé », ce qui déclenche la double validation par défaut (F-24)."""
    confidence = min(diagnosis_confidence, fix_confidence)
    reasons = []
    unknown = [c["name"] for c in checks if c["passed"] is None and c["name"] != "reproduction"]
    for name in unknown:
        confidence *= 0.9
        reasons.append(f"contrôle non évaluable : {_CHECK_LABEL.get(name, name)}")
    files = [c["path"] for c in changes]
    new_files = [c["path"] for c in changes if c.get("before") is None]
    if len(files) > 3:
        reasons.append(f"{len(files)} fichiers modifiés")
    downstream = list((impact or {}).get("downstream_models") or [])
    exposures = list((impact or {}).get("exposures") or [])
    if downstream:
        reasons.append(f"{len(downstream)} modèle(s) en aval : {', '.join(downstream[:5])}")
    if exposures:
        names = ", ".join(str(e.get("name")) for e in exposures[:5])
        reasons.append(f"{len(exposures)} tableau(x) de bord ou usage(s) en aval : {names}")
    rows = _sample_rows(outputs)
    if rows and rows["before"] != rows["after"]:
        reasons.append(
            f"{rows['before'] - rows['after']} ligne(s) de l'échantillon sur {rows['before']} "
            "ne sortent plus du modèle corrigé"
        )
    wide = len(exposures) >= HIGH_IMPACT_EXPOSURES or len(downstream) >= HIGH_IMPACT_MODELS
    level: RiskLevel = (
        "high"
        if confidence < 0.5 or len(files) > 3 or wide
        else "medium"
        if confidence < 0.75 or unknown or exposures
        else "low"
    )
    return Risk(
        confidence=round(confidence, 3),
        level=level,
        files=files,
        new_files=new_files,
        reasons=reasons,
        downstream_models=downstream,
        exposures=exposures,
        sample_rows=rows,
    )


class Submitter(Protocol):
    async def open(
        self,
        tenant_id: UUID,
        repository: str,
        request: dict[str, Any],
        provider: GitProvider = "github",
    ) -> PullRequest | None: ...


class GitHubSubmitter:
    def __init__(self, db: Database, github: GitHubApp) -> None:
        self._db = db
        self._github = github

    async def open(
        self,
        tenant_id: UUID,
        repository: str,
        request: dict[str, Any],
        provider: GitProvider = "github",
    ) -> PullRequest | None:
        if provider != "github":
            return None
        async with self._db.tenant(tenant_id) as conn:
            installation = await installation_id(conn)
        if installation is None:
            return None
        token = await self._github.repository_token(installation, repository)
        if request.get("base_revision") is None:
            # Retour arrière : on part de l'état actuel de la branche, correctif fusionné.
            request = {
                **request,
                "base_revision": await self._github.branch_head(
                    token, repository, request["base_branch"]
                ),
            }
        return await self._github.open_pull_request(token, repository, **request)


class SubmitResult(BaseModel):
    outcome: SubmitOutcome
    risk: Risk | None = None
    pr_url: str | None = None
    # Sans Pull Request (politique du tenant, pas de dépôt GitHub), le correctif testé entre
    # quand même dans la file de validation : la décision humaine reste possible.
    queued: bool = False


SkipReason = Literal["held_by_policy", "local_repository", "no_git_connection"]


async def _queue_without_pull_request(
    db: Database, tenant_id: UUID, incident_id: UUID, fix_id: UUID, risk: Risk, reason: SkipReason
) -> None:
    async with db.tenant(tenant_id) as conn:
        await conn.execute(
            "update app.fixes set status = 'submitted', risk = %s, pr_skipped_reason = %s, "
            "updated_at = now() where id = %s and status = 'tested'",
            (Jsonb(risk.model_dump()), reason, fix_id),
        )
        await conn.execute(
            "update app.incidents set status = 'awaiting_validation', updated_at = now() "
            "where id = %s",
            (incident_id,),
        )
        await audit.record(
            conn,
            AGENT,
            "fix.submitted",
            "fix",
            fix_id,
            {
                "pr_url": None,
                "risk": risk.level,
                "confidence": risk.confidence,
                "without_pull_request": reason,
            },
        )


def _origin_label(fix: dict[str, Any]) -> str:
    if fix.get("origin") == "memory":
        return "correctif déjà validé, réutilisé"
    if fix.get("rule_id"):
        return f"règle `{fix['rule_id']}`"
    return "généré par le modèle de langage"


def _inert(text: str) -> str:
    """Texte du modèle rendu inerte dans le Markdown de GitHub : ni mention qui notifierait
    quelqu'un, ni balise HTML, ni rupture de la citation."""
    text = " ".join(text.split())
    return (
        text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("@", "@\u200b")
    )


def pull_request_body(fix: dict[str, Any], risk: Risk, checks: list[dict[str, Any]]) -> str:
    lines = [
        "## Correctif proposé par le pipeline auto-réparateur",
        "",
        f"**Pipeline :** {fix['pipeline_name']}  ",
        f"**Erreur :** `{fix['error_message'][:300]}`",
        "",
        "### Diagnostic",
        "",
        fix["cause"],
        "",
        *(
            [
                f"> {_inert(fix['explanation'])}",
                ">",
                "> _Explication rédigée par le modèle de langage._",
                "",
            ]
            if fix.get("explanation")
            else []
        ),
        f"Catégorie : {fix['category']} / {fix['subcategory']} — {_origin_label(fix)}.",
        "",
        "### Correctif",
        "",
        fix["summary"],
        "",
        *[f"- {note}" for note in fix["notes"]],
        "",
        "### Preuve de test en sandbox",
        "",
        "| Contrôle | Résultat | Détail |",
        "| --- | --- | --- |",
        *[
            f"| {_CHECK_LABEL.get(c['name'], c['name'])} | {_CHECK_MARK[c['passed']]} | "
            f"{str(c['detail']).replace('|', '/')} |"
            for c in checks
        ],
        "",
        "### Risque",
        "",
        f"Confiance **{risk.confidence:.0%}**, risque **{_RISK_LABEL[risk.level]}**.",
        *[f"- {reason}" for reason in risk.reasons],
        "",
        "---",
        "Rien n'a été appliqué. Cette Pull Request attend votre validation : fusionnez-la pour "
        "appliquer le correctif, ou fermez-la pour le rejeter.",
    ]
    return "\n".join(lines)


async def submit_step(
    db: Database, tenant_id: UUID, incident_id: UUID, submitter: Submitter | None
) -> SubmitResult:
    """Étape 7 : Pull Request du correctif testé, puis attente de la décision humaine. Sans
    Pull Request possible, le correctif attend la décision dans la file de validation."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            """
            select f.id, f.attempt, f.status, f.summary, f.notes, f.changes, f.rule_id, f.origin,
                   f.confidence::float as fix_confidence, f.base_branch, f.base_revision,
                   d.cause, d.explanation, d.category, d.subcategory,
                   d.confidence::float as diagnosis_confidence,
                   i.error_message, i.pipeline_id, p.name as pipeline_name, p.repository,
                   p.git_provider,
                   f.impact,
                   (select t.checks from app.test_reports t where t.fix_id = f.id
                    order by t.created_at desc limit 1) as checks,
                   (select t.outputs from app.test_reports t where t.fix_id = f.id
                    order by t.created_at desc limit 1) as outputs
            from app.fixes f
            join app.incidents i on i.id = f.incident_id
            join app.pipelines p on p.id = i.pipeline_id
            left join app.diagnoses d on d.id = f.diagnosis_id
            where f.incident_id = %s
            order by f.attempt desc
            limit 1
            """,
            (incident_id,),
        )
        fix = await cur.fetchone()
        if fix is None or fix["status"] in {"proposed", "test_failed"}:
            return SubmitResult(outcome="not_tested")
        if fix["status"] != "tested":
            return SubmitResult(outcome="already_handled")
        if not await agent_is_active(conn, fix["pipeline_id"], incident_id):
            return SubmitResult(outcome="agent_paused")
        policy = await policy_for(conn)

    checks = fix["checks"] or []
    risk = assess_risk(
        diagnosis_confidence=fix["diagnosis_confidence"] or 0.0,
        fix_confidence=fix["fix_confidence"],
        checks=checks,
        changes=fix["changes"],
        impact=fix["impact"],
        outputs=fix["outputs"],
    )
    held = [
        reason
        for reason, broken in (
            (
                f"confiance {risk.confidence:.0%} sous le seuil du tenant "
                f"({policy.min_fix_confidence:.0%})",
                risk.confidence < policy.min_fix_confidence,
            ),
            (
                f"{len(risk.files)} fichiers modifiés, au-delà de la limite du tenant "
                f"({policy.max_changed_files})",
                len(risk.files) > policy.max_changed_files,
            ),
        )
        if broken
    ]
    if held:
        # La politique du tenant l'emporte : pas de Pull Request, un humain reprend la main.
        async with db.tenant(tenant_id) as conn:
            await audit.record(
                conn, AGENT, "fix.held_by_policy", "fix", fix["id"], {"reasons": held}
            )
        await _queue_without_pull_request(
            db, tenant_id, incident_id, fix["id"], risk, "held_by_policy"
        )
        return SubmitResult(outcome="held_by_policy", risk=risk, queued=True)
    if not fix["repository"] or not fix["base_branch"] or not fix["base_revision"]:
        # Correctif préparé depuis un dossier local (développement) : aucune révision GitHub
        # sur laquelle bâtir la branche, même si le pipeline pointe depuis vers GitHub.
        await _queue_without_pull_request(
            db, tenant_id, incident_id, fix["id"], risk, "local_repository"
        )
        return SubmitResult(outcome="no_git_connection", risk=risk, queued=True)
    if submitter is None:
        await _queue_without_pull_request(
            db, tenant_id, incident_id, fix["id"], risk, "no_git_connection"
        )
        return SubmitResult(outcome="no_git_connection", risk=risk, queued=True)

    branch = f"autorepair/incident-{str(incident_id)[:8]}-{fix['attempt']}"
    pull = await submitter.open(
        tenant_id,
        fix["repository"],
        {
            "base_branch": fix["base_branch"],
            "base_revision": fix["base_revision"],
            "branch": branch,
            "changes": [FileChange(c["path"], c.get("before"), c["after"]) for c in fix["changes"]],
            "commit_message": f"fix(autorepair): {fix['summary']}",
            "title": f"Correctif automatique : {fix['summary']}",
            "body": pull_request_body(fix, risk, checks),
        },
        fix["git_provider"],
    )
    if pull is None:
        await _queue_without_pull_request(
            db, tenant_id, incident_id, fix["id"], risk, "no_git_connection"
        )
        return SubmitResult(outcome="no_git_connection", risk=risk, queued=True)

    async with db.tenant(tenant_id) as conn:
        await conn.execute(
            """
            update app.fixes
            set status = 'submitted', risk = %s, branch = %s, pr_number = %s, pr_url = %s,
                updated_at = now()
            where id = %s
            """,
            (Jsonb(risk.model_dump()), pull.branch, pull.number, pull.url, fix["id"]),
        )
        await conn.execute(
            "update app.incidents set status = 'awaiting_validation', updated_at = now() "
            "where id = %s",
            (incident_id,),
        )
        await audit.record(
            conn,
            AGENT,
            "fix.submitted",
            "fix",
            fix["id"],
            {"pr_url": pull.url, "risk": risk.level, "confidence": risk.confidence},
        )
    return SubmitResult(outcome="submitted", risk=risk, pr_url=pull.url)


class RollbackResult(BaseModel):
    outcome: Literal["proposed", "already_handled", "not_rolled_back", "no_git_connection"]
    pr_url: str | None = None


async def rollback_step(
    db: Database, tenant_id: UUID, fix_id: UUID, submitter: Submitter
) -> RollbackResult:
    """Retour arrière automatique (F-25) : Pull Request qui restaure l'état d'avant le correctif.
    Elle reste soumise à validation, comme tout changement proposé par l'agent."""
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            """
            select f.status, f.summary, f.changes, f.base_branch, f.pr_url, f.revert_pr_url,
                   f.incident_id, p.repository, p.git_provider
            from app.fixes f
            join app.incidents i on i.id = f.incident_id
            join app.pipelines p on p.id = i.pipeline_id
            where f.id = %s
            """,
            (fix_id,),
        )
        fix = await cur.fetchone()
    if fix is None or fix["status"] != "rolled_back":
        return RollbackResult(outcome="not_rolled_back")
    if fix["revert_pr_url"]:
        return RollbackResult(outcome="already_handled", pr_url=fix["revert_pr_url"])
    if not fix["repository"] or not fix["base_branch"]:
        return RollbackResult(outcome="no_git_connection")

    restored = [
        FileChange(c["path"], c["after"], c["before"])
        for c in fix["changes"]
        if c.get("before") is not None
    ]
    created = [c["path"] for c in fix["changes"] if c.get("before") is None]
    pull = await submitter.open(
        tenant_id,
        fix["repository"],
        {
            "base_branch": fix["base_branch"],
            "base_revision": None,
            "branch": f"autorepair/revert-{str(fix_id)[:8]}",
            "changes": restored,
            "deletions": created,
            "commit_message": f"revert(autorepair): {fix['summary']}",
            "title": f"Retour arrière : {fix['summary']}",
            "body": (
                "## Retour arrière automatique\n\n"
                f"Le correctif {fix['pr_url']} a été fusionné, mais le pipeline échoue toujours "
                "avec la même erreur. Cette Pull Request restaure l'état d'avant le correctif.\n\n"
                "Rien n'a été appliqué : elle attend votre validation. L'incident est repassé "
                "à un humain."
            ),
        },
        fix["git_provider"],
    )
    if pull is None:
        return RollbackResult(outcome="no_git_connection")
    async with db.tenant(tenant_id) as conn:
        await conn.execute(
            "update app.fixes set revert_pr_number = %s, revert_pr_url = %s, updated_at = now() "
            "where id = %s",
            (pull.number, pull.url, fix_id),
        )
        await audit.record(
            conn, AGENT, "fix.rollback_proposed", "fix", fix_id, {"pr_url": pull.url}
        )
    return RollbackResult(outcome="proposed", pr_url=pull.url)
