# ruff: noqa: E501
"""Connecteurs Prefect, Dagster et dbt Cloud (F-04) : runs terminés, logs d'échec, relance."""

import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx
import psycopg
import pytest
from core_factories import TenantWithOwner, make_tenant

from autorepair_core import pipelines
from autorepair_core.connectors import service as connectors
from autorepair_core.connectors.orchestrators import (
    DagsterClient,
    DagsterConfig,
    DbtCloudClient,
    DbtCloudConfig,
    Orchestrator,
    OrchestratorError,
    PrefectClient,
    PrefectConfig,
)
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy.models import Actor

LOG = 'psycopg.errors.UndefinedColumn: column "amount_eur" does not exist'
NOW = datetime(2026, 10, 25, 12, tzinfo=UTC)

Handler = Callable[[httpx.Request], httpx.Response]


class Recorder:
    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)


def prefect(request: httpx.Request) -> httpx.Response:
    if request.headers.get("authorization") != "Bearer pnu_cle":
        return httpx.Response(401)
    path, body = request.url.path, json.loads(request.content or b"{}")
    if path.endswith("/deployments/filter"):
        return httpx.Response(200, json=[])
    if path.endswith("/flow_runs/filter"):
        assert body["flow_runs"]["deployment_id"] == {"any_": ["dep-1"]}
        return httpx.Response(
            200,
            json=[
                {
                    "id": "run-ko",
                    "state": {"type": "FAILED"},
                    "start_time": "2026-10-25T10:00:00Z",
                    "end_time": "2026-10-25T10:01:00Z",
                },
                {
                    "id": "run-ok",
                    "state": {"type": "COMPLETED"},
                    "start_time": "2026-10-25T09:00:00Z",
                    "end_time": "2026-10-25T09:01:00Z",
                },
            ],
        )
    if path.endswith("/logs/filter"):
        assert body["logs"]["flow_run_id"] == {"any_": ["run-ko"]}
        return httpx.Response(200, json=[{"message": "Début du flow"}, {"message": LOG}])
    if path.endswith("/deployments/dep-1/create_flow_run"):
        return httpx.Response(201, json={"id": "relance-1"})
    return httpx.Response(404)


def dagster(request: httpx.Request) -> httpx.Response:
    if request.headers.get("dagster-cloud-api-token") != "jeton-dagster":
        return httpx.Response(401)
    body = json.loads(request.content)
    query = body["query"]
    if "version" in query and "runsOrError" not in query:
        return httpx.Response(200, json={"data": {"version": "1.9.0"}})
    if "runsOrError" in query:
        assert body["variables"]["job"] == "orders_job"
        runs = [
            {
                "runId": "r-ko",
                "status": "FAILURE",
                "startTime": 1761386400.0,
                "endTime": 1761386460.0,
            },
            {
                "runId": "r-ok",
                "status": "SUCCESS",
                "startTime": 1761382800.0,
                "endTime": 1761382860.0,
            },
        ]
        return httpx.Response(
            200, json={"data": {"runsOrError": {"__typename": "Runs", "results": runs}}}
        )
    if "logsForRun" in query:
        events = [
            {"__typename": "MessageEvent", "message": "Lancement", "stepKey": None},
            {
                "__typename": "ExecutionStepFailureEvent",
                "stepKey": "load_orders",
                "error": {"message": LOG, "stack": ['  File "load.py", line 3']},
            },
        ]
        return httpx.Response(
            200, json={"data": {"logsForRun": {"__typename": "EventConnection", "events": events}}}
        )
    if "launchRun" in query:
        selector = body["variables"]["params"]["selector"]
        assert selector == {
            "repositoryLocationName": "etl",
            "repositoryName": "__repository__",
            "jobName": "orders_job",
        }
        return httpx.Response(
            200,
            json={
                "data": {
                    "launchRun": {"__typename": "LaunchRunSuccess", "run": {"runId": "relance-2"}}
                }
            },
        )
    return httpx.Response(400)


def dbt_cloud(request: httpx.Request) -> httpx.Response:
    if request.headers.get("authorization") != "Token dbtc_jeton":
        return httpx.Response(401)
    path = request.url.path.removeprefix("/api/v2/accounts/42")
    if path == "/jobs/":
        return httpx.Response(200, json={"data": []})
    if path == "/runs/":
        assert request.url.params["job_definition_id"] == "77"
        runs = [
            {
                "id": 1001,
                "status": 20,
                "started_at": "2026-10-25T10:00:00Z",
                "finished_at": "2026-10-25T10:02:00Z",
            },
            {
                "id": 1000,
                "status": 10,
                "started_at": "2026-10-25T09:00:00Z",
                "finished_at": "2026-10-25T09:02:00Z",
            },
            {
                "id": 999,
                "status": 30,
                "started_at": "2026-10-25T08:00:00Z",
                "finished_at": "2026-10-25T08:01:00Z",
            },
            {
                "id": 900,
                "status": 20,
                "started_at": "2026-10-01T08:00:00Z",
                "finished_at": "2026-10-01T08:01:00Z",
            },
        ]
        return httpx.Response(200, json={"data": runs})
    if path == "/runs/1001/":
        steps = [
            {"name": "dbt deps", "status": 10, "logs": "ok"},
            {
                "name": "dbt run",
                "status": 20,
                "logs": f"Database Error in model fct_orders\n  {LOG}",
            },
        ]
        return httpx.Response(200, json={"data": {"id": 1001, "run_steps": steps}})
    if path == "/jobs/77/run/":
        return httpx.Response(200, json={"data": {"id": 1002}})
    return httpx.Response(404)


CASES: dict[str, dict[str, Any]] = {
    "prefect": {
        "orchestrator": "prefect",
        "external_id": "dep-1",
        "config": {"api_url": "https://api.prefect.test/api/accounts/a/workspaces/w"},
        "secret": "pnu_cle",
        "handler": prefect,
        "relaunch": "relance-1",
        "task": None,
    },
    "dagster": {
        "orchestrator": "dagster",
        "external_id": "orders_job",
        "config": {
            "graphql_url": "https://acme.dagster.test/prod/graphql",
            "repository_location": "etl",
        },
        "secret": "jeton-dagster",
        "handler": dagster,
        "relaunch": "relance-2",
        "task": "load_orders",
    },
    "dbt_cloud": {
        "orchestrator": "dbt",
        "external_id": "77",
        "config": {"base_url": "https://emea.dbt.test", "account_id": 42},
        "secret": "dbtc_jeton",
        "handler": dbt_cloud,
        "relaunch": "1002",
        "task": "dbt run",
    },
}


def factory(recorder: Recorder) -> connectors.OrchestratorFactory:
    transport = httpx.MockTransport(recorder)

    def build(kind: str, config: dict[str, Any], secret: str | None) -> Orchestrator:
        if kind == "prefect":
            return PrefectClient(PrefectConfig.model_validate(config), secret, transport)
        if kind == "dagster":
            return DagsterClient(DagsterConfig.model_validate(config), secret, transport)
        return DbtCloudClient(DbtCloudConfig.model_validate(config), secret, transport)

    return build


async def setup(
    db: Database, store: SecretStore, created: TenantWithOwner, kind: str, secret: str
) -> connectors.Connector:
    case = CASES[kind]
    actor = Actor(type="user", id=created.owner.id)
    connector = await connectors.create_connector(
        db, store, created.tenant.id, actor, kind=kind, name=f"{kind}-prod",  # type: ignore[arg-type]
        config=case["config"], secret=secret,
    )  # fmt: skip
    pipeline = await pipelines.create_pipeline(
        db, created.tenant.id, actor, name="Commandes",
        orchestrator=case["orchestrator"], external_id=case["external_id"],
    )  # fmt: skip
    await connectors.attach_pipeline(db, created.tenant.id, actor, pipeline.id, connector.id)
    return connector


@pytest.mark.parametrize("kind", list(CASES))
async def test_poll_turns_a_failed_run_into_an_incident(
    db: Database, kind: str, admin_url: str
) -> None:
    case = CASES[kind]
    created = await make_tenant(db)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    connector = await setup(db, store, created, kind, case["secret"])
    recorder = Recorder(case["handler"])

    assert (
        await connectors.check_connector(
            db, store, created.tenant.id, connector.id, orchestrators=factory(recorder)
        )
        == "ok"
    )
    results = await connectors.poll_orchestrator(
        db, store, created.tenant.id, connector.id, factory(recorder), now=NOW
    )

    # Un échec et un succès (annulés et runs trop anciens ignorés pour dbt Cloud).
    assert sorted(r.incident_created for r in results) == [False, True]
    [incident] = await detection.list_incidents(db, created.tenant.id, created.owner.id)
    assert "amount_eur" in (incident.error_message or "")
    assert incident.task_id == case["task"]
    [stored] = await connectors.list_connectors(db, created.tenant.id, created.owner.id)
    assert stored.health == "ok" and case["secret"] not in stored.model_dump_json()

    # Relance après un correctif appliqué : le run vérifie la réparation (F-25).
    with psycopg.connect(admin_url) as conn:
        fix_id = conn.execute(
            "insert into app.fixes (tenant_id, incident_id, origin, form, summary, diff, changes, confidence, status) "
            "values (%s, %s, 'rule', 'code', 's', '', '[]', 0.9, 'applied') returning id",
            (created.tenant.id, incident.id),
        ).fetchone()[0]  # type: ignore[index]
    relaunched = await connectors.relaunch_after_fix(
        db, store, created.tenant.id, fix_id, orchestrators=factory(recorder)
    )
    assert (relaunched.outcome, relaunched.run_id) == ("relaunched", case["relaunch"])


@pytest.mark.parametrize("kind", list(CASES))
async def test_bad_credentials_mark_the_connector_in_error(db: Database, kind: str) -> None:
    created = await make_tenant(db)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    connector = await setup(db, store, created, kind, "mauvais-secret")
    recorder = Recorder(CASES[kind]["handler"])

    with pytest.raises(OrchestratorError, match="authentification"):
        await connectors.poll_orchestrator(
            db, store, created.tenant.id, connector.id, factory(recorder)
        )
    [stored] = await connectors.list_connectors(db, created.tenant.id, created.owner.id)
    assert stored.health == "error" and "authentification" in (stored.last_error or "")


def test_configurations_are_validated() -> None:
    with pytest.raises(ValueError):
        PrefectConfig.model_validate({"api_url": "ftp://prefect"})
    with pytest.raises(ValueError):
        DbtCloudConfig.model_validate({"account_id": "pas-un-nombre"})
    with pytest.raises(OrchestratorError, match="jeton"):
        DbtCloudClient(DbtCloudConfig(account_id=1), None)
