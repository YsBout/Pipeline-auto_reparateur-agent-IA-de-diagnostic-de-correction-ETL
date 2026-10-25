import json
import os
import secrets as pysecrets

import httpx
import psycopg
import pytest
from core_factories import TenantWithOwner, make_tenant

from autorepair_core import pipelines
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import RunEvent
from autorepair_core.notifications import service as notifications
from autorepair_core.notifications.senders import DeliveryError, HttpSender, Message
from autorepair_core.notifications.service import ChannelCreate
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

SLACK = "https://hooks.slack.com/services/T000/B000/secret-du-webhook"


class FakeSender:
    def __init__(self, fail: bool = False) -> None:
        self.emails: list[tuple[list[str], Message]] = []
        self.slacks: list[tuple[str, Message]] = []
        self.fail = fail

    async def email(self, recipients: list[str], message: Message) -> None:
        if self.fail:
            raise DeliveryError("serveur de messagerie indisponible")
        self.emails.append((recipients, message))

    async def slack(self, webhook_url: str, message: Message) -> None:
        self.slacks.append((webhook_url, message))


@pytest.fixture
def store(db: Database) -> SecretStore:
    return SecretStore(db, LocalKeyProvider(os.urandom(32)))


async def open_incident(db: Database, created: TenantWithOwner, pipeline: str = "orders") -> None:
    event = RunEvent.model_validate(
        {
            "pipeline": {"external_id": pipeline, "name": f"Pipeline {pipeline}"},
            "run": {"external_id": pysecrets.token_hex(4)},
            "error": {"type": "KeyError", "message": f"'colonne_{pysecrets.token_hex(3)}'"},
        }
    )
    await detection.ingest_run(db, created.tenant.id, Actor(type="system"), event)


async def test_dispatch_by_severity_and_without_history(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    await open_incident(db, created)  # avant le canal : jamais envoyé
    await notifications.create_channel(
        db,
        store,
        tid,
        actor,
        ChannelCreate(
            kind="email", name="astreinte", recipients=["oncall@exemple.fr"], min_severity="warning"
        ),
    )
    await notifications.create_channel(
        db,
        store,
        tid,
        actor,
        ChannelCreate(kind="slack", name="data", slack_webhook_url=SLACK, min_severity="critical"),
    )
    await open_incident(db, created)

    sender = FakeSender()
    result = await notifications.dispatch(db, store, tid, sender, app_url="https://app.test")

    assert result == {"sent": 1, "failed": 0}
    [(recipients, message)] = sender.emails
    assert recipients == ["oncall@exemple.fr"]
    assert message.title == "Panne détectée — Pipeline orders"
    assert message.link and message.link.startswith("https://app.test/incidents/")
    assert sender.slacks == []  # gravité « warning » sous le seuil « critical » du canal Slack

    # Rien n'est renvoyé deux fois.
    assert await notifications.dispatch(db, store, tid, sender) == {"sent": 0, "failed": 0}

    async with db.tenant(tid) as conn:
        await audit.record(
            conn, Actor(type="system"), "agent.escalated", "incident", None, {"attempts": 3}
        )
    await notifications.dispatch(db, store, tid, sender)
    [(url, critical)] = sender.slacks
    assert url == SLACK and critical.title == "Panne à traiter par un humain"


async def test_pipeline_filter(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    followed = await pipelines.create_pipeline(
        db, tid, actor, name="Suivi", orchestrator="webhook", external_id="suivi"
    )
    await notifications.create_channel(
        db,
        store,
        tid,
        actor,
        ChannelCreate(
            kind="email", name="equipe", recipients=["a@exemple.fr"], pipeline_ids=[followed.id]
        ),
    )
    await open_incident(db, created, "autre")
    await open_incident(db, created, "suivi")
    sender = FakeSender()
    await notifications.dispatch(db, store, tid, sender)
    assert [m.title for _, m in sender.emails] == ["Panne détectée — Suivi"]


async def test_failures_are_recorded(db: Database, store: SecretStore, admin_url: str) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    await notifications.create_channel(
        db, store, tid, actor, ChannelCreate(kind="email", name="x", recipients=["a@exemple.fr"])
    )
    await open_incident(db, created)
    assert await notifications.dispatch(db, store, tid, FakeSender(fail=True)) == {
        "sent": 0,
        "failed": 1,
    }
    with psycopg.connect(admin_url) as conn:
        row = conn.execute(
            "select status, error from app.notifications where tenant_id = %s", (tid,)
        ).fetchone()
    assert row == ("failed", "serveur de messagerie indisponible")


async def test_slack_webhook_is_a_secret(db: Database, store: SecretStore, admin_url: str) -> None:
    created = await make_tenant(db)
    channel = await notifications.create_channel(
        db,
        store,
        created.tenant.id,
        Actor(type="user", id=created.owner.id),
        ChannelCreate(kind="slack", name="s", slack_webhook_url=SLACK),
    )
    assert "secret-du-webhook" not in channel.model_dump_json()
    with psycopg.connect(admin_url) as conn:
        dump = conn.execute(
            "select string_agg(t::text, ' ') from app.notification_channels t"
        ).fetchone()
    assert dump is not None and "secret-du-webhook" not in str(dump[0])


async def test_http_sender_payloads() -> None:
    requests: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={})

    sender = HttpSender(
        email_api_key="re_test",
        email_from="agent@exemple.fr",
        transport=httpx.MockTransport(handle),
    )
    message = Message(
        "Correctif prêt à valider — Ventes",
        ["Renommage de colonne."],
        "https://github.com/acme/shop/pull/7",
        "Voir la Pull Request",
    )
    await sender.email(["a@exemple.fr"], message)
    await sender.slack(SLACK, message)
    with pytest.raises(DeliveryError):
        await sender.slack("https://evil.example/hook", message)
    await sender.close()

    email = json.loads(requests[0].content)
    assert requests[0].headers["authorization"] == "Bearer re_test"
    assert (
        email["to"] == ["a@exemple.fr"]
        and "Voir la Pull Request : https://github.com/acme/shop/pull/7" in email["text"]
    )
    slack = json.loads(requests[1].content)
    assert slack["blocks"][-1]["elements"][0]["url"] == "https://github.com/acme/shop/pull/7"


async def test_unreachable_provider_is_a_delivery_error() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("délai dépassé", request=request)

    sender = HttpSender(
        email_api_key="re_test",
        email_from="agent@exemple.fr",
        transport=httpx.MockTransport(handle),
    )
    message = Message("Titre", ["Ligne."])
    with pytest.raises(DeliveryError, match="injoignable"):
        await sender.email(["a@exemple.fr"], message)
    with pytest.raises(DeliveryError, match="injoignable"):
        await sender.slack(SLACK, message)
    await sender.close()


def test_channel_validation() -> None:
    with pytest.raises(ValueError):
        ChannelCreate(kind="slack", name="x", slack_webhook_url="https://evil.example/hook")
    with pytest.raises(ValueError):
        ChannelCreate(kind="email", name="x", recipients=["pas-un-email"])


def test_submitted_fix_links_to_the_decision_screen() -> None:
    context = {
        "fix_id": "f1",
        "incident_id": "i1",
        "pipeline": "Ventes",
        "cause": "Colonne renommée",
        "pr_url": "https://github.com/acme/shop/pull/7",
    }
    email = notifications.render(
        "fix.submitted", {}, context, "https://app.exemple.fr/", channel="email"
    )
    assert email.link == "https://app.exemple.fr/validations?fix=f1&via=email"
    assert "Pull Request : https://github.com/acme/shop/pull/7" in email.lines
    slack = notifications.render(
        "fix.submitted", {}, context, "https://app.exemple.fr", channel="slack"
    )
    assert slack.link == "https://app.exemple.fr/validations?fix=f1"
    reminder = notifications.render(
        "fix.validation_reminder", {"hours": 48, "reminder": 2}, context, "https://app.exemple.fr"
    )
    assert reminder.link == "https://app.exemple.fr/validations?fix=f1"
    assert "Pull Request ouverte depuis 48 h, sans décision (rappel 2)." in reminder.lines


def test_escalation_says_why_the_agent_stopped() -> None:
    message = notifications.render(
        "agent.escalated", {"attempts": 1, "reason": "tokens"}, {"incident_id": "i1"}, None
    )
    assert "Motif : plafond de jetons de l'incident atteint" in message.lines


def test_invitation_message_carries_the_token_in_the_fragment() -> None:
    from datetime import UTC, datetime

    message = notifications.invitation_message(
        "Acme", "Validateur", "https://app.exemple.fr", "a+b/c", datetime(2026, 11, 1, tzinfo=UTC)
    )
    assert message.link == "https://app.exemple.fr/invitations/accept#token=a%2Bb%2Fc"
    assert "Validateur" in message.lines[0] and "01/11/2026" in message.lines[1]
