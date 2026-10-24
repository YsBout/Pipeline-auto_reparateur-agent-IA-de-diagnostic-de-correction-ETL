"""Webhooks sortants (F-35) : les événements du journal d'audit, signés, vers les systèmes du
client.

Chaque endpoint suit le journal avec son propre curseur : les événements partent dans l'ordre,
au moins une fois, et un endpoint en panne ne bloque pas les autres. Après un échec, le même
événement est retenté avec un délai croissant ; au bout d'un jour d'échecs, l'endpoint est
désactivé et l'administrateur prévenu.

Protection contre les requêtes vers le réseau interne (SSRF) : HTTPS seulement, ni
identifiants ni port exotique dans l'URL, adresse résolue publique, aucune redirection suivie.
"""

import asyncio
import hashlib
import hmac
import ipaddress
import json
import secrets as pysecrets
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import httpx
from pydantic import BaseModel, Field, StringConstraints

from autorepair_core.db import Database, fetch_one
from autorepair_core.notifications.service import context_for
from autorepair_core.secrets import SecretNotFoundError, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

# Événements publiés. Le contenu de chaque événement reste un résumé : identifiants, pipeline,
# liens ; jamais de logs ni d'échantillons.
EVENTS = (
    "incident.opened",
    "incident.resolved",
    "agent.escalated",
    "fix.submitted",
    "fix.approved",
    "fix.rejected",
    "fix.verification_failed",
    "fix.rollback_proposed",
    "fix.held_by_policy",
    "fix.approval_recorded",
    "fix.approval_policy_bypassed",
    "connector.unhealthy",
    "connector.recovered",
)
BATCH = 100
TIMEOUT_SECONDS = 10
MAX_BACKOFF = timedelta(hours=1)
DISABLE_AFTER = timedelta(days=1)
SIGNATURE_HEADER = "X-Autorepair-Signature"

AGENT = Actor(type="system")
Resolver = Callable[[str], Awaitable[list[str]]]


class WebhookError(Exception):
    pass


class EndpointCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
    events: list[str] = Field(
        default_factory=list, description="Événements suivis ; vide = tous les événements."
    )


class Endpoint(BaseModel):
    id: UUID
    name: str
    url: str
    events: list[str]
    enabled: bool
    failures: int
    disabled_reason: str | None
    created_at: datetime


class CreatedEndpoint(Endpoint):
    # Affiché une seule fois : sert au client à vérifier la signature des livraisons.
    signing_secret: str


class Delivery(BaseModel):
    id: UUID
    audit_seq: int
    event: str
    status: str
    response_status: int | None
    error: str | None
    created_at: datetime


def check_url(url: str) -> str:
    """Refuse ce qui viserait autre chose qu'un service public en HTTPS."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise WebhookError("l'URL doit être en HTTPS")
    if parts.username or parts.password:
        raise WebhookError("pas d'identifiants dans l'URL : la signature authentifie l'envoi")
    if parts.port not in (None, 443, 8443):
        raise WebhookError("port non autorisé (443 ou 8443)")
    try:
        address = ipaddress.ip_address(parts.hostname)
    except ValueError:
        if parts.hostname == "localhost" or parts.hostname.endswith(".localhost"):
            raise WebhookError("adresse interne refusée") from None
    else:
        # `is_global` est une propriété d'ipaddress, pas une méthode.
        if not address.is_global:  # nosemgrep: is-function-without-parentheses
            raise WebhookError("adresse interne refusée")
    return url


def _is_public(address: str) -> bool:
    # `is_global` est une propriété d'ipaddress, pas une méthode.
    return ipaddress.ip_address(address).is_global  # nosemgrep: is-function-without-parentheses


async def system_resolver(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, 443)
    return [str(info[4][0]) for info in infos]


async def ensure_public(url: str, resolver: Resolver) -> None:
    """À l'envoi : toutes les adresses du nom doivent être publiques (DNS qui changerait)."""
    host = urlsplit(url).hostname or ""
    try:
        addresses = await resolver(host)
    except OSError as exc:
        raise WebhookError(f"nom introuvable : {host}") from exc
    if not addresses or not all(_is_public(a) for a in addresses):
        raise WebhookError("adresse interne refusée")


def sign(secret: str, timestamp: int, body: bytes) -> str:
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"t={timestamp},v1={digest.hexdigest()}"


def verify_signature(secret: str, header: str, body: bytes, *, tolerance: int = 300) -> bool:
    """Vérification côté client, fournie pour la documentation et les tests."""
    fields = dict(part.split("=", 1) for part in header.split(",") if "=" in part)
    try:
        timestamp = int(fields["t"])
    except (KeyError, ValueError):
        return False
    if abs(time.time() - timestamp) > tolerance:
        return False
    return hmac.compare_digest(sign(secret, timestamp, body), header)


async def create_endpoint(
    db: Database, store: SecretStore, tenant_id: UUID, actor: Actor, body: EndpointCreate
) -> CreatedEndpoint:
    url = check_url(body.url)
    unknown = sorted(set(body.events) - set(EVENTS))
    if unknown:
        raise WebhookError(f"événements inconnus : {unknown}")
    endpoint_id = uuid4()
    secret_name = f"webhook.{endpoint_id}"
    signing_secret = f"whsec_{pysecrets.token_urlsafe(32)}"
    await store.put(tenant_id, actor, secret_name, signing_secret)
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            """
            insert into app.webhook_endpoints
              (id, tenant_id, name, url, events, secret_name, last_seq)
            values (%s, app.current_tenant_id(), %s, %s, %s, %s,
                    (select coalesce(max(seq), 0) from app.audit_events))
            returning id, name, url, events, enabled, failures, disabled_reason, created_at
            """,
            (endpoint_id, body.name, url, sorted(set(body.events)), secret_name),
        )
        endpoint = Endpoint.model_validate(await fetch_one(cur))
        await audit.record(
            conn,
            actor,
            "webhook.created",
            "webhook",
            endpoint_id,
            {"url": url, "events": body.events},
        )
    return CreatedEndpoint(**endpoint.model_dump(), signing_secret=signing_secret)


async def list_endpoints(db: Database, tenant_id: UUID, user_id: UUID) -> list[Endpoint]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select id, name, url, events, enabled, failures, disabled_reason, created_at "
            "from app.webhook_endpoints order by name"
        )
        return [Endpoint.model_validate(row) for row in await cur.fetchall()]


async def set_enabled(
    db: Database, tenant_id: UUID, actor: Actor, endpoint_id: UUID, enabled: bool
) -> Endpoint:
    """Réactiver un endpoint repart du prochain événement : l'arriéré n'est pas rejoué."""
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            """
            update app.webhook_endpoints
            set enabled = %s, failures = 0, next_attempt_at = null,
                disabled_reason = case when %s then null
                  else 'désactivé par un administrateur' end,
                last_seq = case when %s and not enabled
                  then (select coalesce(max(seq), 0) from app.audit_events) else last_seq end
            where id = %s
            returning id, name, url, events, enabled, failures, disabled_reason, created_at
            """,
            (enabled, enabled, enabled, endpoint_id),
        )
        row = await cur.fetchone()
        if row is None:
            raise WebhookError("webhook introuvable")
        await audit.record(
            conn,
            actor,
            "webhook.enabled" if enabled else "webhook.disabled",
            "webhook",
            endpoint_id,
        )
    return Endpoint.model_validate(row)


async def delete_endpoint(
    db: Database, store: SecretStore, tenant_id: UUID, actor: Actor, endpoint_id: UUID
) -> None:
    async with db.tenant(tenant_id, actor.id) as conn:
        cur = await conn.execute(
            "delete from app.webhook_endpoints where id = %s returning secret_name", (endpoint_id,)
        )
        row = await cur.fetchone()
        if row is None:
            raise WebhookError("webhook introuvable")
        await audit.record(conn, actor, "webhook.deleted", "webhook", endpoint_id)
    await store.delete(tenant_id, actor, row["secret_name"])


async def list_deliveries(
    db: Database, tenant_id: UUID, user_id: UUID, endpoint_id: UUID, limit: int = 50
) -> list[Delivery]:
    async with db.tenant(tenant_id, user_id) as conn:
        cur = await conn.execute(
            "select id, audit_seq, event, status, response_status, error, created_at "
            "from app.webhook_deliveries where endpoint_id = %s "
            "order by created_at desc limit %s",
            (endpoint_id, limit),
        )
        return [Delivery.model_validate(row) for row in await cur.fetchall()]


def payload(
    tenant_id: UUID, endpoint_id: UUID, event: dict[str, Any], context: dict[str, Any]
) -> dict[str, Any]:
    data = {k: v for k, v in context.items() if k not in {"error_message", "cause"}}
    if event["object_id"]:
        data[f"{event['object_type']}_id"] = event["object_id"]
    return {
        # Identifiant stable : le client dédoublonne les livraisons retentées.
        "id": str(uuid5(NAMESPACE_URL, f"{endpoint_id}:{event['seq']}")),
        "event": event["action"],
        "created_at": event["created_at"].isoformat(),
        "tenant_id": str(tenant_id),
        "data": {k: str(v) if isinstance(v, UUID) else v for k, v in data.items()},
    }


def _backoff(failures: int) -> timedelta:
    return min(timedelta(minutes=2 ** min(failures, 10)), MAX_BACKOFF)


async def dispatch(
    db: Database,
    store: SecretStore,
    tenant_id: UUID,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver = system_resolver,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, int]:
    """Livre, pour chaque endpoint actif et dû, les événements pas encore livrés."""
    delivered = failed = 0
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "select id, url, events, secret_name, last_seq, failures, next_attempt_at, created_at "
            "from app.webhook_endpoints where enabled "
            "and (next_attempt_at is null or next_attempt_at <= %s)",
            (now(),),
        )
        endpoints = await cur.fetchall()
    async with httpx.AsyncClient(
        transport=transport, timeout=TIMEOUT_SECONDS, follow_redirects=False
    ) as http:
        for endpoint in endpoints:
            ok, ko = await _deliver_endpoint(db, store, tenant_id, endpoint, http, resolver, now)
            delivered, failed = delivered + ok, failed + ko
    return {"delivered": delivered, "failed": failed}


async def _deliver_endpoint(
    db: Database,
    store: SecretStore,
    tenant_id: UUID,
    endpoint: dict[str, Any],
    http: httpx.AsyncClient,
    resolver: Resolver,
    now: Callable[[], datetime],
) -> tuple[int, int]:
    wanted = list(endpoint["events"]) or list(EVENTS)
    async with db.tenant(tenant_id) as conn:
        cur = await conn.execute(
            "select seq, action, object_type, object_id, created_at from app.audit_events "
            "where seq > %s and action = any(%s) order by seq limit %s",
            (endpoint["last_seq"], wanted, BATCH),
        )
        events = await cur.fetchall()
        contexts = [await context_for(conn, e["object_type"], e["object_id"]) for e in events]
    if not events:
        return 0, 0
    try:
        secret = await store.get(tenant_id, endpoint["secret_name"])
    except SecretNotFoundError:
        secret = None

    delivered = 0
    for event, context in zip(events, contexts, strict=True):
        body = json.dumps(payload(tenant_id, endpoint["id"], event, context)).encode()
        status_code: int | None = None
        error: str | None = None
        try:
            if secret is None:
                raise WebhookError("secret de signature introuvable")
            await ensure_public(endpoint["url"], resolver)
            # Le corps de la réponse n'est jamais lu : un endpoint hostile ne peut pas saturer
            # la mémoire du worker.
            async with http.stream(
                "POST",
                endpoint["url"],
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "autorepair-webhooks/1",
                    "X-Autorepair-Event": event["action"],
                    "X-Autorepair-Delivery": json.loads(body)["id"],
                    SIGNATURE_HEADER: sign(secret, int(time.time()), body),
                },
            ) as response:
                status_code = response.status_code
            if not 200 <= status_code < 300:
                error = f"réponse HTTP {status_code}"
        except WebhookError as exc:
            error = str(exc)
        except httpx.HTTPError as exc:
            error = f"envoi impossible : {type(exc).__name__}"

        async with db.tenant(tenant_id) as conn:
            await conn.execute(
                "insert into app.webhook_deliveries "
                "(tenant_id, endpoint_id, audit_seq, event, status, response_status, error) "
                "values (app.current_tenant_id(), %s, %s, %s, %s, %s, %s)",
                (
                    endpoint["id"],
                    event["seq"],
                    event["action"],
                    "failed" if error else "delivered",
                    status_code,
                    error,
                ),
            )
            if error is None:
                delivered += 1
                await conn.execute(
                    "update app.webhook_endpoints set last_seq = %s, failures = 0, "
                    "next_attempt_at = null where id = %s",
                    (event["seq"], endpoint["id"]),
                )
                continue
            # Échec : l'ordre est conservé, le même événement sera retenté plus tard.
            failures = endpoint["failures"] + 1
            cur = await conn.execute(
                "select min(created_at) as since from app.webhook_deliveries "
                "where endpoint_id = %s and audit_seq = %s and status = 'failed'",
                (endpoint["id"], event["seq"]),
            )
            since = (await fetch_one(cur))["since"]
            if now() - since >= DISABLE_AFTER:
                await conn.execute(
                    "update app.webhook_endpoints set enabled = false, failures = %s, "
                    "disabled_reason = %s where id = %s",
                    (failures, f"échecs pendant plus d'un jour : {error}", endpoint["id"]),
                )
                await audit.record(
                    conn, AGENT, "webhook.suspended", "webhook", endpoint["id"], {"error": error}
                )
            else:
                await conn.execute(
                    "update app.webhook_endpoints set failures = %s, next_attempt_at = %s "
                    "where id = %s",
                    (failures, now() + _backoff(failures), endpoint["id"]),
                )
        return delivered, 1
    return delivered, 0


async def tenants_with_webhooks(db: Database, limit: int = 1000) -> list[UUID]:
    async with db.anonymous() as conn:
        cur = await conn.execute("select tenant_id from app.tenants_with_webhooks(%s)", (limit,))
        return [row["tenant_id"] for row in await cur.fetchall()]
