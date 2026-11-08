# ruff: noqa: E501
import json
import os
from datetime import UTC, datetime
from typing import Any

import httpx
import psycopg
import pytest
from core_factories import TenantWithOwner, make_tenant

from autorepair_core import network, pipelines
from autorepair_core.connectors import service as connectors
from autorepair_core.connectors.airflow import AirflowClient
from autorepair_core.connectors.orchestrators import OrchestratorError
from autorepair_core.connectors.service import AirflowConfig
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy import audit
from autorepair_core.tenancy.models import Actor

LOG = "\n".join(
    [
        "[2026-10-23, 06:00:02 UTC] {taskinstance.py:2890} ERROR - Task failed with exception",
        "Traceback (most recent call last):",
        '  File "/opt/airflow/dags/orders.py", line 42, in load',
        "KeyError: 'client_id'",
    ]
)


class FakeAirflow:
    def __init__(self, version: str = "v1") -> None:
        self.version = version
        self.requests: list[httpx.Request] = []
        self.triggered: list[dict[str, Any]] = []
        self.runs = [
            {
                "dag_run_id": "scheduled__2026-10-23T06:00",
                "state": "failed",
                "start_date": "2026-10-23T06:00:00Z",
                "end_date": "2026-10-23T06:00:05Z",
            },
            {
                "dag_run_id": "scheduled__2026-10-22T06:00",
                "state": "success",
                "start_date": "2026-10-22T06:00:00Z",
                "end_date": "2026-10-22T06:02:00Z",
            },
        ]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.headers.get("authorization") not in {
            "Basic YWlyZmxvdzpzM2NyM3Q=",
            "Bearer jeton-airflow",
        }:
            return httpx.Response(401)
        prefix = f"/api/{self.version}"
        path = request.url.path.removeprefix(prefix)
        if path == "/dags":
            return httpx.Response(200, json={"dags": [], "total_entries": 1})
        if path == "/dags/orders_daily/dagRuns" and request.method == "GET":
            return httpx.Response(200, json={"dag_runs": self.runs})
        if path == "/dags/orders_daily/dagRuns" and request.method == "POST":
            self.triggered.append(json.loads(request.content))
            return httpx.Response(200, json={"dag_run_id": "manual__relance"})
        if path.endswith("/taskInstances"):
            return httpx.Response(
                200,
                json={
                    "task_instances": [
                        {"task_id": "extract", "state": "success", "try_number": 1},
                        {"task_id": "load", "state": "failed", "try_number": 2},
                    ]
                },
            )
        if path.endswith("/taskInstances/load/logs/2"):
            assert request.headers["accept"] == "text/plain"
            return httpx.Response(200, text=LOG)
        return httpx.Response(404)


@pytest.fixture
def store(db: Database) -> SecretStore:
    return SecretStore(db, LocalKeyProvider(os.urandom(32)))


def factory(fake: FakeAirflow) -> connectors.AirflowFactory:
    def build(config: AirflowConfig, secret: str | None) -> AirflowClient:
        if config.auth == "bearer":
            return AirflowClient(
                config.base_url,
                api_version=config.api_version,
                token=secret,
                transport=fake.transport(),
            )
        return AirflowClient(
            config.base_url,
            api_version=config.api_version,
            username=config.username,
            password=secret,
            transport=fake.transport(),
        )

    return build


async def airflow_setup(
    db: Database,
    store: SecretStore,
    created: TenantWithOwner,
    *,
    secret: str = "s3cr3t",
    version: str = "v1",
    auth: str = "basic",
) -> connectors.Connector:
    actor = Actor(type="user", id=created.owner.id)
    connector = await connectors.create_connector(
        db, store, created.tenant.id, actor, kind="airflow", name="airflow-prod",
        config={"base_url": "https://airflow.test", "api_version": version, "auth": auth, "username": "airflow"}, secret=secret,
    )  # fmt: skip
    pipeline = await pipelines.create_pipeline(
        db,
        created.tenant.id,
        actor,
        name="Commandes",
        orchestrator="airflow",
        external_id="orders_daily",
    )
    await connectors.attach_pipeline(db, created.tenant.id, actor, pipeline.id, connector.id)
    return connector


async def test_poll_reads_runs_tasks_and_logs(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    connector = await airflow_setup(db, store, created)
    fake = FakeAirflow()

    results = await connectors.poll_orchestrator(
        db,
        store,
        created.tenant.id,
        connector.id,
        connectors.default_orchestrator_factory(factory(fake)),
        now=datetime(2026, 10, 23, 7, tzinfo=UTC),
    )

    assert sorted(r.incident_created for r in results) == [False, True]
    [incident] = await detection.list_incidents(db, created.tenant.id, created.owner.id)
    assert (incident.error_type, incident.error_message, incident.task_id) == (
        "KeyError",
        "'client_id'",
        "load",
    )
    list_call = next(r for r in fake.requests if r.url.path.endswith("/dagRuns"))
    assert list_call.url.params.get_list("state") == ["failed", "success"]
    assert list_call.url.params["end_date_gte"] == "2026-10-22T07:00:00+00:00"
    [stored] = await connectors.list_connectors(db, created.tenant.id, created.owner.id)
    assert stored.health == "ok" and stored.has_secret and "s3cr3t" not in stored.model_dump_json()

    # Deuxième passage : mêmes runs relus (chevauchement), aucun doublon.
    again = await connectors.poll_orchestrator(
        db,
        store,
        created.tenant.id,
        connector.id,
        connectors.default_orchestrator_factory(factory(fake)),
    )
    assert all(r.duplicate_run for r in again)
    second_list = [r for r in fake.requests if r.url.path.endswith("/dagRuns")][-1]
    assert second_list.url.params["end_date_gte"] == "2026-10-23T05:55:05+00:00"


async def test_health_probe_reports_bad_credentials(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    connector = await airflow_setup(db, store, created, secret="mauvais")
    assert (
        await connectors.check_connector(
            db, store, created.tenant.id, connector.id, factory(FakeAirflow())
        )
        == "error"
    )
    [stored] = await connectors.list_connectors(db, created.tenant.id, created.owner.id)
    assert stored.last_error == "authentification Airflow refusée"


async def test_relaunch_after_applied_fix(db: Database, store: SecretStore, admin_url: str) -> None:

    created = await make_tenant(db)
    connector = await airflow_setup(
        db, store, created, version="v2", auth="bearer", secret="jeton-airflow"
    )
    fake = FakeAirflow(version="v2")
    await connectors.poll_orchestrator(
        db,
        store,
        created.tenant.id,
        connector.id,
        connectors.default_orchestrator_factory(factory(fake)),
    )
    [incident] = await detection.list_incidents(db, created.tenant.id, created.owner.id)
    with psycopg.connect(admin_url) as conn:
        fix_id = conn.execute(
            "insert into app.fixes (tenant_id, incident_id, origin, form, summary, diff, changes, confidence, status) "
            "values (%s, %s, 'rule', 'code', 's', '', '[]', 0.9, 'applied') returning id",
            (created.tenant.id, incident.id),
        ).fetchone()[0]  # type: ignore[index]

    result = await connectors.relaunch_after_fix(
        db, store, created.tenant.id, fix_id, factory(fake)
    )

    assert (result.outcome, result.run_id) == ("relaunched", "manual__relance")
    # API v2 (Airflow 3) : logical_date explicite.
    assert fake.triggered == [{"conf": {"autorepair_fix_id": str(fix_id)}, "logical_date": None}]
    assert (await audit.list_events(db, created.tenant.id, created.owner.id))[
        -1
    ].action == "pipeline.relaunched"


async def test_polling_list_skips_paused_tenants(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    connector = await airflow_setup(db, store, created)
    assert (created.tenant.id, connector.id) in await connectors.connectors_to_poll(
        db, "airflow", limit=10_000
    )
    await pipelines.set_tenant_agent_paused(
        db, created.tenant.id, Actor(type="user", id=created.owner.id), True
    )
    assert (created.tenant.id, connector.id) not in await connectors.connectors_to_poll(
        db, "airflow", limit=10_000
    )


async def test_config_is_validated(db: Database, store: SecretStore) -> None:
    created = await make_tenant(db)
    with pytest.raises(ValueError):
        await connectors.create_connector(
            db,
            store,
            created.tenant.id,
            Actor(type="user", id=created.owner.id),
            kind="airflow",
            name="x",
            config={"base_url": "ftp://x"},
            secret=None,
        )


async def test_hosted_platform_refuses_internal_connector_targets(
    db: Database, store: SecretStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plateforme hébergée : pas d'orchestrateur sur une adresse interne (SSRF), ni à
    l'enregistrement, ni à la connexion si le DNS du nom bascule ensuite."""
    created = await make_tenant(db)
    actor = Actor(type="user", id=created.owner.id)
    dns = {"airflow.test": ["93.184.215.20"]}

    async def resolver(host: str, port: int) -> list[str]:
        return dns[host]

    monkeypatch.setattr(connectors, "_hosted", lambda: True)
    monkeypatch.setattr(network, "system_resolver", resolver)
    with pytest.raises(connectors.ConnectorError, match="adresse interne"):
        await connectors.create_connector(
            db, store, created.tenant.id, actor, kind="airflow", name="interne",
            config={"base_url": "https://169.254.169.254", "username": "a"}, secret="s",
        )  # fmt: skip
    connector = await airflow_setup(db, store, created)
    fake = FakeAirflow()
    # Le nom bascule vers le service de métadonnées du cloud après l'enregistrement.
    dns["airflow.test"] = ["169.254.169.254"]
    assert (
        await connectors.check_connector(db, store, created.tenant.id, connector.id, factory(fake))
        == "error"
    )
    with pytest.raises(OrchestratorError, match="adresse interne"):
        await connectors.poll_orchestrator(
            db, store, created.tenant.id, connector.id,
            connectors.default_orchestrator_factory(factory(fake)),
        )  # fmt: skip
    assert fake.requests == []  # aucune requête partie vers l'adresse interne
    [stored] = await connectors.list_connectors(db, created.tenant.id, created.owner.id)
    assert stored.last_error is not None and "adresse interne" in stored.last_error
