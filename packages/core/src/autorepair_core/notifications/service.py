"""Canaux de notification et distribution des événements du journal d'audit (F-32)."""

from datetime import datetime
from typing import Annotated, Any, Literal
from urllib.parse import quote
from uuid import UUID, uuid4

from pydantic import BaseModel, EmailStr, Field, StringConstraints

from autorepair_core.db import Connection, Database, fetch_one
from autorepair_core.notifications.senders import DeliveryError, Message, Sender
from autorepair_core.secrets import SecretNotFoundError, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

Severity = Literal["info", "warning", "critical"]
_RANK = {"info": 0, "warning": 1, "critical": 2}
BATCH = 200

# Action du journal -> (gravité, titre). Seules ces actions sont notifiées.
RULES: dict[str, tuple[Severity, str]] = {
    "incident.opened": ("warning", "Panne détectée"),
    "fix.submitted": ("info", "Correctif prêt à valider"),
    "incident.resolved": ("info", "Incident résolu"),
    "agent.escalated": ("critical", "Panne à traiter par un humain"),
    "fix.verification_failed": ("critical", "Le correctif fusionné n'a pas réparé"),
    "fix.rollback_proposed": ("critical", "Retour arrière proposé"),
    "connector.unhealthy": ("warning", "Connecteur en erreur"),
    "connector.recovered": ("info", "Connecteur rétabli"),
    "contract.drift_detected": ("warning", "Dérive de schéma détectée avant la panne"),
    "llm.budget_warning": ("warning", "Budget LLM consommé à 80 %"),
    "agent.paused": ("warning", "Agent mis en pause"),
    "webhook.suspended": ("warning", "Webhook sortant suspendu après un jour d'échecs"),
    "fix.held_by_policy": ("warning", "Correctif retenu par la politique du tenant"),
    "fix.approval_recorded": ("info", "Second validateur attendu"),
    "fix.validation_reminder": ("warning", "Correctif toujours en attente de décision"),
    "fix.approval_policy_bypassed": (
        "critical",
        "Correctif fusionné sans la double validation exigée",
    ),
    "tenant.deletion_requested": ("critical", "Suppression du tenant programmée"),
}

# Notifications qui appellent une décision : leur lien mène à la file de validation.
_DECISION_ACTIONS = {"fix.submitted", "fix.approval_recorded", "fix.validation_reminder"}
ESCALATION_REASONS = {
    "attempts": "tentatives de correction épuisées",
    "tokens": "plafond de jetons de l'incident atteint",
    "duration": "durée maximale de l'incident atteinte",
}


class ChannelCreate(BaseModel):
    kind: Literal["email", "slack"]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    recipients: list[EmailStr] = Field(default_factory=list, max_length=50)
    slack_webhook_url: (
        Annotated[str, StringConstraints(pattern=r"^https://hooks\.slack\.com/")] | None
    ) = None
    min_severity: Severity = "warning"
    pipeline_ids: list[UUID] = Field(default_factory=list)


class ChannelUpdate(BaseModel):
    """Le type ne change pas ; sans nouvelle URL Slack, l'ancienne est gardée."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    recipients: list[EmailStr] = Field(default_factory=list, max_length=50)
    slack_webhook_url: (
        Annotated[str, StringConstraints(pattern=r"^https://hooks\.slack\.com/")] | None
    ) = None
    min_severity: Severity = "warning"
    pipeline_ids: list[UUID] = Field(default_factory=list)
    enabled: bool = True


class Channel(BaseModel):
    id: UUID
    kind: Literal["email", "slack"]
    name: str
    recipients: list[str]
    min_severity: Severity
    pipeline_ids: list[UUID]
    enabled: bool
    created_at: datetime


class ChannelError(Exception):
    pass


async def create_channel(
    db: Database, secrets: SecretStore, tenant_id: UUID, actor: Actor, body: ChannelCreate
) -> Channel:
    if body.kind == "email" and not body.recipients:
        raise ChannelError("au moins un destinataire")
    if body.kind == "slack" and not body.slack_webhook_url:
        raise ChannelError("URL du webhook Slack requise")
    channel_id = uuid4()
    secret = f"notification.{channel_id}" if body.kind == "slack" else None
    if secret and body.slack_webhook_url:
        await secrets.put(tenant_id, actor, secret, body.slack_webhook_url)
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            """
            insert into app.notification_channels
              (id, tenant_id, kind, name, recipients, secret_name, min_severity, pipeline_ids,
               last_seq)
            values (%s, app.current_tenant_id(), %s, %s, %s, %s, %s, %s,
                    (select coalesce(max(seq), 0) from app.audit_events))
            returning id, kind, name, recipients, min_severity, pipeline_ids, enabled, created_at
            """,
            (
                channel_id,
                body.kind,
                body.name,
                [str(r) for r in body.recipients],
                secret,
                body.min_severity,
                body.pipeline_ids,
            ),
        )
        channel = Channel.model_validate(await fetch_one(cur))
        await audit.record(
            conn,
            actor,
            "notification_channel.created",
            "notification_channel",
            channel_id,
            {"kind": body.kind},
        )
    return channel


async def update_channel(
    db: Database,
    secrets: SecretStore,
    tenant_id: UUID,
    actor: Actor,
    channel_id: UUID,
    body: ChannelUpdate,
) -> Channel:
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            "select kind, secret_name from app.notification_channels where id = %s",
            (channel_id,),
        )
        row = await cur.fetchone()
    if row is None:
        raise ChannelError("canal introuvable")
    if row["kind"] == "email" and not body.recipients:
        raise ChannelError("au moins un destinataire")
    if row["kind"] == "slack" and body.slack_webhook_url and row["secret_name"]:
        await secrets.put(tenant_id, actor, row["secret_name"], body.slack_webhook_url)
    recipients = [str(r) for r in body.recipients] if row["kind"] == "email" else []
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            """
            update app.notification_channels
            set name = %s, recipients = %s, min_severity = %s, pipeline_ids = %s, enabled = %s
            where id = %s
            returning id, kind, name, recipients, min_severity, pipeline_ids, enabled, created_at
            """,
            (body.name, recipients, body.min_severity, body.pipeline_ids, body.enabled, channel_id),
        )
        channel = Channel.model_validate(await fetch_one(cur))
        await audit.record(
            conn,
            actor,
            "notification_channel.updated",
            "notification_channel",
            channel_id,
            {"webhook_replaced": bool(body.slack_webhook_url)},
        )
    return channel


async def list_channels(db: Database, tenant_id: UUID, user_id: UUID) -> list[Channel]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select id, kind, name, recipients, min_severity, pipeline_ids, enabled, created_at "
            "from app.notification_channels order by name"
        )
        return [Channel.model_validate(row) for row in await cur.fetchall()]


async def delete_channel(
    db: Database, secrets: SecretStore, tenant_id: UUID, actor: Actor, channel_id: UUID
) -> None:
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            "delete from app.notification_channels where id = %s returning secret_name",
            (channel_id,),
        )
        row = await cur.fetchone()
        if row is None:
            raise ChannelError("canal introuvable")
        await audit.record(
            conn, actor, "notification_channel.deleted", "notification_channel", channel_id
        )
    if row["secret_name"]:
        await secrets.delete(tenant_id, actor, row["secret_name"])


async def context_for(conn: Connection, object_type: str, object_id: str | None) -> dict[str, Any]:
    """Pipeline, incident et liens utiles derrière un événement."""
    if not object_id:
        return {}
    if object_type == "incident":
        query = """
            select i.id as incident_id, i.pipeline_id, p.name as pipeline, i.error_message,
                   (select d.cause from app.diagnoses d where d.incident_id = i.id
                    order by d.created_at desc limit 1) as cause, null::text as pr_url
            from app.incidents i join app.pipelines p on p.id = i.pipeline_id
            where i.id::text = %s"""
    elif object_type == "fix":
        query = """
            select f.id as fix_id, i.id as incident_id, i.pipeline_id, p.name as pipeline,
                   i.error_message, f.summary as cause,
                   coalesce(f.revert_pr_url, f.pr_url) as pr_url
            from app.fixes f join app.incidents i on i.id = f.incident_id
            join app.pipelines p on p.id = i.pipeline_id
            where f.id::text = %s"""
    elif object_type == "pipeline":
        query = """
            select p.id as pipeline_id, p.name as pipeline
            from app.pipelines p where p.id::text = %s"""
    else:
        return {}
    cur = await conn.execute(query, (object_id,))
    return dict(await cur.fetchone() or {})


def render(
    action: str,
    data: dict[str, Any],
    context: dict[str, Any],
    app_url: str | None,
    *,
    channel: str | None = None,
) -> Message:
    _, title = RULES[action]
    lines = []
    if context.get("pipeline"):
        title = f"{title} — {context['pipeline']}"
    if context.get("error_message") and action in {
        "incident.opened",
        "agent.escalated",
        "fix.verification_failed",
    }:
        lines.append(f"Erreur : {str(context['error_message'])[:300]}")
    if context.get("cause"):
        lines.append(str(context["cause"])[:500])
    if action == "agent.escalated":
        lines.append(f"Tentatives : {data.get('attempts', '?')}")
        if data.get("reason") in ESCALATION_REASONS:
            lines.append(f"Motif : {ESCALATION_REASONS[data['reason']]}")
    if action == "fix.validation_reminder":
        lines.append(
            f"Pull Request ouverte depuis {data.get('hours', '?')} h, sans décision "
            f"(rappel {data.get('reminder', '?')})."
        )
    if action.startswith("connector."):
        lines.append(
            f"Connecteur : {data.get('name')}"
            + (f" — {data['error']}" if data.get("error") else "")
        )
    if action == "contract.drift_detected":
        lines.append(f"Table : {data.get('relation')}")
        lines.extend(f"- {change}" for change in data.get("changes", []))
    if action == "fix.held_by_policy":
        lines.extend(f"- {reason}" for reason in data.get("reasons", []))
    if action == "tenant.deletion_requested":
        lines.append(
            f"Toutes les données seront effacées le {data.get('scheduled_for', '?')[:10]}, "
            "sauf annulation par le propriétaire."
        )
    if action == "webhook.suspended":
        lines.append(f"Dernière erreur : {data.get('error')}")
    if action == "fix.approval_recorded":
        lines.append(
            f"Approbations : {data.get('approvals', '?')} sur {data.get('required', '?')} ; "
            "un autre validateur doit approuver."
        )
    if action == "fix.approval_policy_bypassed":
        lines.append(
            f"Fusion faite dans {data.get('channel')} par {data.get('login') or 'inconnu'}, avec "
            f"{data.get('approvals', 0)} approbation(s) sur {data.get('required', '?')} exigées."
        )
    if action == "llm.budget_warning":
        lines.append(
            f"Consommation du mois : {float(data.get('usage', 0)):.0%} du budget du profil."
        )
    if action in _DECISION_ACTIONS and context.get("fix_id") and app_url:
        # Décision dans l'interface, après connexion : un lien qui déciderait seul serait
        # déclenché par les antivirus de messagerie qui ouvrent les liens (F-23).
        via = "&via=email" if channel == "email" else ""
        if context.get("pr_url"):
            lines.append(f"Pull Request : {context['pr_url']}")
        return Message(
            title,
            lines,
            f"{app_url.rstrip('/')}/validations?fix={context['fix_id']}{via}",
            "Approuver ou rejeter",
        )
    if context.get("pr_url"):
        return Message(title, lines, str(context["pr_url"]), "Voir la Pull Request")
    if context.get("incident_id") and app_url:
        return Message(
            title,
            lines,
            f"{app_url.rstrip('/')}/incidents/{context['incident_id']}",
            "Voir l'incident",
        )
    return Message(title, lines)


async def dispatch(
    db: Database,
    secrets: SecretStore,
    tenant_id: UUID,
    sender: Sender,
    *,
    app_url: str | None = None,
) -> dict[str, int]:
    """Envoie, pour chaque canal actif, les événements notifiables pas encore traités."""
    sent = failed = 0
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "select id, kind, recipients, secret_name, min_severity, pipeline_ids, last_seq "
            "from app.notification_channels where enabled"
        )
        channels = await cur.fetchall()
    for channel in channels:
        async with db.tenant(tenant_id) as conn:
            cur = await conn.execute(
                "select seq, action, object_type, object_id, data from app.audit_events "
                "where seq > %s and action = any(%s) order by seq limit %s",
                (channel["last_seq"], list(RULES), BATCH),
            )
            events = await cur.fetchall()
            contexts = [await context_for(conn, e["object_type"], e["object_id"]) for e in events]
        webhook = None
        if channel["kind"] == "slack":
            try:
                webhook = await secrets.get(tenant_id, channel["secret_name"])
            except SecretNotFoundError:
                webhook = None
        last = channel["last_seq"]
        for event, context in zip(events, contexts, strict=True):
            last = event["seq"]
            severity, _ = RULES[event["action"]]
            if _RANK[severity] < _RANK[channel["min_severity"]]:
                continue
            if (
                channel["pipeline_ids"]
                and context.get("pipeline_id") not in channel["pipeline_ids"]
            ):
                continue
            message = render(
                event["action"], event["data"], context, app_url, channel=channel["kind"]
            )
            error = None
            try:
                if channel["kind"] == "email":
                    await sender.email(list(channel["recipients"]), message)
                elif webhook is None:
                    raise DeliveryError("webhook Slack introuvable")
                else:
                    await sender.slack(webhook, message)
                sent += 1
            except DeliveryError as exc:
                error, failed = str(exc), failed + 1
            async with db.tenant(tenant_id) as conn:
                await conn.execute(
                    "insert into app.notifications "
                    "(tenant_id, channel_id, audit_seq, action, status, error) "
                    "values (app.current_tenant_id(), %s, %s, %s, %s, %s) on conflict do nothing",
                    (
                        channel["id"],
                        event["seq"],
                        event["action"],
                        "failed" if error else "sent",
                        error,
                    ),
                )
        async with db.tenant(tenant_id) as conn:
            await conn.execute(
                "update app.notification_channels set last_seq = %s where id = %s",
                (last, channel["id"]),
            )
    return {"sent": sent, "failed": failed}


async def tenants_with_channels(db: Database, limit: int = 1000) -> list[UUID]:
    async with db.anonymous() as conn:
        cur = await conn.execute("select tenant_id from app.tenants_with_channels(%s)", (limit,))
        return [row["tenant_id"] for row in await cur.fetchall()]


def invitation_message(
    tenant_name: str, role_name: str, app_url: str, token: str, expires_at: datetime
) -> Message:
    """E-mail d'invitation (F-01). Le jeton voyage dans le fragment de l'URL : il n'apparaît
    dans aucun journal de serveur web."""
    return Message(
        f"Invitation à rejoindre {tenant_name} sur le pipeline auto-réparateur",
        [
            f"Vous êtes invité à rejoindre le tenant « {tenant_name} » avec le rôle {role_name}.",
            f"Le lien est valable jusqu'au {expires_at:%d/%m/%Y %H:%M} (UTC), une seule fois.",
            "Si vous n'attendiez pas cette invitation, ignorez cet e-mail.",
        ],
        f"{app_url.rstrip('/')}/invitations/accept#token={quote(token, safe='')}",
        "Rejoindre le tenant",
    )
