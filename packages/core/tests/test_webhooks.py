"""Webhooks sortants (F-35) et limites de débit (chapitre 8)."""

import json
import os
import secrets as pysecrets
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from core_factories import TenantWithOwner, make_tenant

from autorepair_core import ratelimit
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import RunEvent
from autorepair_core.notifications import webhooks
from autorepair_core.notifications.webhooks import EndpointCreate, WebhookError
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

URL = "https://hooks.client.example/autorepair"


async def public(host: str) -> list[str]:
    return ["93.184.216.34"]


async def internal(host: str) -> list[str]:
    return ["10.0.0.7"]


class Receiver:
    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.requests: list[httpx.Request] = []

    def transport(self) -> httpx.MockTransport:
        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return httpx.Response(self.status)

        return httpx.MockTransport(handle)


@pytest.fixture
def store(db: Database) -> SecretStore:
    return SecretStore(db, LocalKeyProvider(os.urandom(32)))


async def open_incident(db: Database, created: TenantWithOwner) -> None:
    event = RunEvent.model_validate(
        {
            "pipeline": {"external_id": "orders", "name": "Commandes"},
            "run": {"external_id": pysecrets.token_hex(4)},
            "error": {"type": "KeyError", "message": f"'colonne_{pysecrets.token_hex(3)}'"},
        }
    )
    await detection.ingest_run(db, created.tenant.id, Actor(type="system"), event)


def test_urls_that_would_reach_the_internal_network_are_refused() -> None:
    assert webhooks.check_url(URL) == URL
    for url in [
        "http://hooks.client.example/x",
        "https://127.0.0.1/x",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/x",
        "https://localhost/x",
        "https://user:pass@hooks.client.example/x",
        "https://hooks.client.example:22/x",
    ]:
        with pytest.raises(WebhookError):
            webhooks.check_url(url)


def test_signature_round_trip() -> None:
    body = b'{"event": "incident.opened"}'
    header = webhooks.sign("whsec_test", int(datetime.now(UTC).timestamp()), body)
    assert webhooks.verify_signature("whsec_test", header, body)
    assert not webhooks.verify_signature("whsec_autre", header, body)
    assert not webhooks.verify_signature("whsec_test", header, body + b" ")
    old = webhooks.sign("whsec_test", 1_000_000_000, body)
    assert not webhooks.verify_signature("whsec_test", old, body)


async def test_events_are_signed_and_delivered_once(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    await open_incident(db, created)  # avant l'endpoint : jamais livré
    endpoint = await webhooks.create_endpoint(
        db, store, tid, actor, EndpointCreate(name="siem", url=URL, events=["incident.opened"])
    )
    assert endpoint.signing_secret.startswith("whsec_")
    assert (
        "signing_secret"
        not in (await webhooks.list_endpoints(db, tid, created.owner.id))[0].model_dump()
    )
    await open_incident(db, created)

    receiver = Receiver()
    result = await webhooks.dispatch(
        db, store, tid, transport=receiver.transport(), resolver=public
    )

    assert result == {"delivered": 1, "failed": 0}
    [request] = receiver.requests
    body = json.loads(request.content)
    assert body["event"] == "incident.opened" and body["tenant_id"] == str(tid)
    assert body["data"]["pipeline"] == "Commandes" and "error_message" not in body["data"]
    assert request.headers["X-Autorepair-Event"] == "incident.opened"
    assert request.headers["X-Autorepair-Delivery"] == body["id"]
    assert webhooks.verify_signature(
        endpoint.signing_secret, request.headers["X-Autorepair-Signature"], request.content
    )
    # Déjà livré : rien ne repart.
    again = await webhooks.dispatch(db, store, tid, transport=receiver.transport(), resolver=public)
    assert again == {"delivered": 0, "failed": 0}
    [delivery] = await webhooks.list_deliveries(db, tid, created.owner.id, endpoint.id)
    assert (delivery.status, delivery.response_status) == ("delivered", 200)


async def test_failures_retry_with_backoff_then_suspend(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    endpoint = await webhooks.create_endpoint(
        db, store, tid, actor, EndpointCreate(name="erp", url=URL)
    )
    await open_incident(db, created)
    down = Receiver(status=503)
    start = datetime.now(UTC)

    first = await webhooks.dispatch(
        db, store, tid, transport=down.transport(), resolver=public, now=lambda: start
    )
    assert first == {"delivered": 0, "failed": 1}
    # Délai croissant : pas de nouvelle tentative tout de suite.
    soon = await webhooks.dispatch(
        db, store, tid, transport=down.transport(), resolver=public, now=lambda: start
    )
    assert soon == {"delivered": 0, "failed": 0} and len(down.requests) == 1

    later = start + timedelta(hours=25)
    await webhooks.dispatch(
        db, store, tid, transport=down.transport(), resolver=public, now=lambda: later
    )
    [stored] = await webhooks.list_endpoints(db, tid, created.owner.id)
    assert stored.enabled is False and "réponse HTTP 503" in (stored.disabled_reason or "")
    events = await audit.list_events(db, tid, created.owner.id)
    assert events[-1].action == "webhook.suspended"

    # Réactivé, l'endpoint repart des prochains événements, sans rejouer l'arriéré.
    await webhooks.set_enabled(db, tid, actor, endpoint.id, True)
    up = Receiver()
    resumed = await webhooks.dispatch(db, store, tid, transport=up.transport(), resolver=public)
    assert resumed == {"delivered": 0, "failed": 0}


async def test_an_internal_address_is_never_called(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    endpoint = await webhooks.create_endpoint(
        db, store, tid, actor, EndpointCreate(name="piege", url=URL)
    )
    await open_incident(db, created)
    receiver = Receiver()

    result = await webhooks.dispatch(
        db, store, tid, transport=receiver.transport(), resolver=internal
    )

    assert result["failed"] == 1 and receiver.requests == []
    [delivery] = await webhooks.list_deliveries(db, tid, created.owner.id, endpoint.id)
    assert delivery.error == "adresse interne refusée"


async def test_unknown_events_are_refused(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    with pytest.raises(WebhookError):
        await webhooks.create_endpoint(
            db,
            store,
            created.tenant.id,
            Actor(type="user", id=created.owner.id),
            EndpointCreate(name="x", url=URL, events=["secret.written"]),
        )


async def test_rate_limit_per_caller_and_per_tenant(db: Database) -> None:
    a, b = await make_tenant(db), await make_tenant(db)
    limits = {"user:ada": 2, "tenant": 3}
    # Fenêtre d'une heure : le test ne chevauche pas deux fenêtres.
    hour = 3600
    assert (await ratelimit.hit(db, a.tenant.id, limits, window=hour)).allowed
    assert (await ratelimit.hit(db, a.tenant.id, limits, window=hour)).allowed
    refused = await ratelimit.hit(db, a.tenant.id, limits, window=hour)
    assert not refused.allowed and refused.bucket == "user:ada"
    assert 1 <= refused.retry_after <= hour
    # Un autre appelant du même tenant bute sur la limite du tenant.
    other = await ratelimit.hit(db, a.tenant.id, {"user:bob": 2, "tenant": 3}, window=hour)
    assert not other.allowed and other.bucket == "tenant"
    # Les compteurs sont propres à chaque tenant.
    assert (await ratelimit.hit(db, b.tenant.id, limits, window=hour)).allowed
