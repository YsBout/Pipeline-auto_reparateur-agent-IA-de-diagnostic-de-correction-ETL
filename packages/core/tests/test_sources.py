# ruff: noqa: E501
import os
import secrets as pysecrets
from collections.abc import Iterator
from uuid import UUID

import psycopg
import pytest
from core_factories import make_tenant
from psycopg.conninfo import conninfo_to_dict

from autorepair_core import pipelines
from autorepair_core.agent import diagnosis, repair, verify
from autorepair_core.connectors import postgres
from autorepair_core.connectors import service as connectors
from autorepair_core.connectors.postgres import PostgresConfig
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import RunEvent
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.pipelines import Pipeline
from autorepair_core.sandbox.job import SampleTable
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy.models import Actor

READER_PASSWORD = "lecture-seule-0001"


@pytest.fixture(scope="module")
def client_source(admin_url: str) -> Iterator[PostgresConfig]:
    """Base « client » avec un compte en lecture seule, comme le cahier des charges le demande."""
    params = conninfo_to_dict(admin_url)
    dbname = f"client_src_{pysecrets.token_hex(3)}"
    reader = f"reader_{pysecrets.token_hex(3)}"
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'create database "{dbname}"')
        admin.execute(f"create role {reader} login password '{READER_PASSWORD}'")
    with psycopg.connect(
        admin_url.replace(f"dbname={params['dbname']}", f"dbname={dbname}"), autocommit=True
    ) as conn:
        conn.execute(
            "create table stg_orders (order_id int, customer_email text, amount int, ordered_at date)"
        )
        conn.execute(
            "insert into stg_orders values (1, 'a@x.fr', 10, '2026-10-01'), (2, 'b@x.fr', 25, '2026-10-02')"
        )
        conn.execute(f"grant select on stg_orders to {reader}")
    yield PostgresConfig(
        host=str(params.get("host", "127.0.0.1")),
        port=int(params.get("port", 5432)),
        database=dbname,
        user=reader,
        sslmode="disable",
    )
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(f'drop database if exists "{dbname}" with (force)')
        admin.execute(f"drop role if exists {reader}")


def test_sample_is_read(client_source: PostgresConfig) -> None:
    sample = postgres.sample_tables(
        client_source,
        READER_PASSWORD,
        ["stg_orders", "public.absente", 'stg_orders"; drop table stg_orders; --'],
    )
    assert list(sample) == ["stg_orders"]
    assert sample["stg_orders"].columns == ["order_id", "customer_email", "amount", "ordered_at"]
    assert sample["stg_orders"].rows[0] == [1, "a@x.fr", 10, "2026-10-01"]


def test_connection_is_read_only_even_with_write_rights(
    client_source: PostgresConfig, admin_url: str
) -> None:
    # Même si le client a trop accordé, la plateforme impose la lecture seule.
    with psycopg.connect(admin_url, autocommit=True) as admin:
        params = conninfo_to_dict(admin_url)
        with psycopg.connect(
            admin_url.replace(f"dbname={params['dbname']}", f"dbname={client_source.database}"),
            autocommit=True,
        ) as conn:
            conn.execute(f"grant insert on stg_orders to {client_source.user}")
    with (
        postgres._connect(client_source, READER_PASSWORD) as conn,
        pytest.raises(psycopg.errors.ReadOnlySqlTransaction),
    ):
        conn.execute("insert into stg_orders values (3, 'c@x.fr', 1, '2026-10-03')")
    del admin


def test_refused_connection_is_a_source_error(client_source: PostgresConfig) -> None:
    with pytest.raises(postgres.SourceError):
        postgres.check(client_source.model_copy(update={"user": "inexistant"}), "mauvais")


def test_relations_read_by() -> None:
    assert connectors.relations_read_by(
        "select * from {{ ref('stg_orders') }} join {{ source('raw', 'customers') }} using (id)"
    ) == ["stg_orders", "customers"]
    assert connectors.relations_read_by(
        "select * from staging.orders o join refs r on r.id = o.id"
    ) == ["staging.orders", "refs"]


MODEL = "select\n    order_id,\n    amount_eur\nfrom {{ ref('stg_orders') }}\n"
LOGS = "\n".join(
    [
        "12:00:02  Database Error in model fct_orders (models/marts/fct_orders.sql)",
        '  column "amount_eur" does not exist',
        '  HINT:  Perhaps you meant to reference the column "stg_orders.amount".',
    ]
)


class Repo:
    async def load(self, tenant_id: UUID, pipeline: Pipeline) -> Workspace:
        return Workspace({"dbt_project.yml": "name: shop\n", "models/marts/fct_orders.sql": MODEL})


async def test_agent_reads_its_sample_in_the_source(
    db: Database, client_source: PostgresConfig
) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    source = await connectors.create_connector(
        db,
        store,
        tid,
        actor,
        kind="postgres",
        name="entrepot",
        config=client_source.model_dump(),
        secret=READER_PASSWORD,
    )
    pipeline = await pipelines.create_pipeline(
        db, tid, actor, name="Marts", orchestrator="dbt", external_id="marts"
    )
    await connectors.attach_source(db, tid, actor, pipeline.id, source.id)
    event = RunEvent.model_validate(
        {
            "pipeline": {"external_id": "marts", "orchestrator": "dbt"},
            "run": {"external_id": "r1"},
            "logs": LOGS,
        }
    )
    incident_id = (await detection.ingest_run(db, tid, Actor(type="system"), event)).incident_id
    assert incident_id is not None
    await diagnosis.qualify_incident(db, tid, incident_id)

    async def sampler(pipeline_id: UUID, tables: list[str]) -> dict[str, SampleTable]:
        return await connectors.fetch_sample(db, store, tid, pipeline_id, tables)

    fixed = await repair.fix_step(db, tid, incident_id, Repo(), sampler=sampler)

    assert fixed.outcome == "proposed"
    # L'échantillon lu dans la source sert à prouver le correctif en sandbox.
    tested = await verify.test_step(db, tid, incident_id, LocalRunner(timeout=60))
    assert tested.outcome == "passed" and tested.report is not None
    assert tested.report.inputs["stg_orders"]["row_count"] == 2
    [stored] = await connectors.list_connectors(db, tid, created.owner.id)
    assert stored.health == "ok"
