"""Sentry (erreurs) et Langfuse (appels LLM) : rien de sensible ne part, rien ne bloque."""

import json
from typing import Any, ClassVar
from uuid import uuid4

import httpx
import inngest
import sentry_sdk
from pydantic import BaseModel
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport
from test_assist import UNKNOWN_LOGS, ScriptedLLM, incident, llm_tenant

from autorepair_core.config import Settings
from autorepair_core.db import Database
from autorepair_core.llm.gateway import Gateway
from autorepair_core.llm.tracing import (
    LangfuseTracer,
    TracedCall,
    ingestion_batch,
    tracer_from_settings,
)
from autorepair_core.observability import SentryMiddleware, init_sentry, scrub, tag


def test_sentry_events_carry_no_client_data() -> None:
    event: dict[str, Any] = {
        "request": {
            "data": '{"logs": "secret"}',
            "cookies": {"sb": "x"},
            "query_string": "token=abc",
            "headers": {"Authorization": "Bearer ar_live_x", "User-Agent": "curl"},
        },
        "exception": {
            "values": [
                {
                    "value": "duplicate key: email=jean.dupont@exemple.fr",
                    "stacktrace": {"frames": [{"function": "f", "vars": {"password": "Hunter2"}}]},
                }
            ]
        },
        "breadcrumbs": {"values": [{"message": "appel jean.dupont@exemple.fr", "data": {"a": 1}}]},
    }

    cleaned = json.dumps(scrub(event))

    assert "jean.dupont@exemple.fr" not in cleaned and "Hunter2" not in cleaned
    assert "secret" not in cleaned and "ar_live_x" not in cleaned and "token=abc" not in cleaned
    assert event["request"]["headers"] == {"User-Agent": "curl"}


def test_sentry_stays_off_without_dsn() -> None:
    assert init_sentry(Settings(sentry_dsn=None), "api") is False
    assert tracer_from_settings(Settings(langfuse_public_key=None)) is None


class Captured(Transport):
    events: ClassVar[list[dict[str, Any]]] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        for item in envelope.items:
            if item.type == "event":
                Captured.events.append(json.loads(item.get_bytes()))


async def test_failed_inngest_step_reaches_sentry_tagged_and_masked() -> None:
    sentry_sdk.init(dsn="https://k@o1.ingest.sentry.io/1", transport=Captured, before_send=scrub)  # type: ignore[arg-type]
    try:
        with sentry_sdk.isolation_scope():
            incident_id = uuid4()
            tag(tenant_id=uuid4(), incident_id=incident_id)
            middleware = SentryMiddleware(inngest.Inngest(app_id="t", is_production=False), None)
            await middleware.transform_output(
                inngest.TransformOutputResult(
                    error=RuntimeError("échec pour jean.dupont@exemple.fr"), output=None, step=None
                )
            )
            await middleware.transform_output(
                inngest.TransformOutputResult(error=None, output={"ok": True}, step=None)
            )
        sentry_sdk.flush()
    finally:
        sentry_sdk.init(dsn=None)

    [event] = Captured.events
    assert event["tags"]["incident_id"] == str(incident_id)
    assert "jean.dupont" not in json.dumps(event)


def call(**overrides: Any) -> TracedCall:
    values: dict[str, Any] = {
        "call_id": uuid4(),
        "tenant_id": uuid4(),
        "incident_id": uuid4(),
        "profile_id": uuid4(),
        "provider": "openai",
        "model": "gpt-4o-mini",
        "task": "fix_generation",
        "status": "ok",
        "prompt_tokens": 120,
        "completion_tokens": 30,
        "cost": 0.002,
        "latency_ms": 850,
        "messages": [{"role": "user", "content": "<EMAIL_1>"}],
        "response": "{}",
    }
    return TracedCall(**(values | overrides))


def test_generation_is_attached_to_its_incident_without_content_by_default() -> None:
    traced = call()
    trace, generation = (e["body"] for e in ingestion_batch(traced, capture_content=False)["batch"])

    assert trace["id"] == generation["traceId"] == str(traced.incident_id)
    assert trace["userId"] == str(traced.tenant_id)
    assert generation["usageDetails"] == {"input": 120, "output": 30}
    assert generation["costDetails"] == {"total": 0.002}
    assert generation["level"] == "DEFAULT" and "input" not in generation
    invalid = ingestion_batch(call(status="invalid_output"), capture_content=True)["batch"][1]
    assert invalid["body"]["level"] == "ERROR"
    assert invalid["body"]["statusMessage"] == "invalid_output"
    assert invalid["body"]["input"] == [{"role": "user", "content": "<EMAIL_1>"}]


async def test_tracer_posts_to_langfuse_and_swallows_its_failures() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(207 if len(requests) == 1 else 503)

    tracer = LangfuseTracer(
        "https://langfuse.test/", "pk-lf", "sk-lf", transport=httpx.MockTransport(handler)
    )
    tracer.record(call())
    tracer.record(call())  # Langfuse en panne : l'erreur est journalisée, pas levée.
    await tracer.close()

    assert [r.url.path for r in requests] == ["/api/public/ingestion"] * 2
    assert requests[0].headers["authorization"].startswith("Basic ")
    assert len(json.loads(requests[0].content)["batch"]) == 2


class Recorder:
    def __init__(self) -> None:
        self.calls: list[TracedCall] = []

    def record(self, call: TracedCall) -> None:
        self.calls.append(call)


class Answer(BaseModel):
    text: str


async def test_gateway_traces_every_recorded_call(db: Database) -> None:
    client = ScriptedLLM("pas du json", {"text": "ok"})
    created, gateway = await llm_tenant(db, client)
    recorder = Recorder()
    traced = Gateway(db, gateway._secrets, client, tracer=recorder)
    incident_id = await incident(db, created, UNKNOWN_LOGS)

    for _ in range(2):
        await traced.structured(
            created.tenant.id,
            "fix_generation",
            instructions="Réponds.",
            payload=lambda level: {"question": "?"},
            schema=Answer,
            incident_id=incident_id,
        )

    assert [c.status for c in recorder.calls] == ["invalid_output", "ok"]
    assert {c.tenant_id for c in recorder.calls} == {created.tenant.id}
    assert recorder.calls[1].incident_id == incident_id
    assert (recorder.calls[1].prompt_tokens, recorder.calls[1].model) == (50, "gpt-4o-mini")
