# ruff: noqa: E501
"""Source de fichiers en lecture seule sur stockage S3 (F-07)."""

import os
import secrets
from uuid import UUID

import httpx
import pytest
from core_factories import make_tenant
from pydantic import ValidationError

from autorepair_core.agent import diagnosis, repair, verify
from autorepair_core.connectors import service
from autorepair_core.connectors.files import (
    FileSourceError,
    S3FilesConfig,
    S3FileSource,
    file_references,
)
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.models import RunEvent
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.pipelines import Pipeline
from autorepair_core.sandbox.job import MAX_FILE_BYTES
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.secrets import LocalKeyProvider, SecretStore
from autorepair_core.tenancy.models import Actor

CONFIG = S3FilesConfig(
    endpoint="https://s3.fr-par.scw.cloud",
    bucket="acme-landing",
    region="fr-par",
    prefix="exports/",
    access_key_id="AKREAD",
)
LATIN = "order_id;client\r\n1;Hélène\r\n2;Cédric\r\n".encode("cp1252")


def test_config_is_https_and_stays_under_its_prefix() -> None:
    assert S3FilesConfig.model_validate({**CONFIG.model_dump(), "prefix": "/exports"}).prefix == (
        "exports/"
    )
    for bad in ({"endpoint": "http://s3.local"}, {"prefix": "exports/../secret"}):
        with pytest.raises(ValidationError):
            S3FilesConfig.model_validate({**CONFIG.model_dump(), **bad})


def test_references_come_from_the_error_and_stay_under_the_prefix() -> None:
    text = "\n".join(
        [
            "INFO - Lecture de s3://acme-landing/exports/2026/orders.csv",
            "INFO - Référentiel s3://autre-compartiment/exports/x.csv ignoré",
            "INFO - s3://acme-landing/prive/paie.csv hors préfixe",
            "    df = pd.read_csv('/data/in/clients.csv', sep=';')",
            '  File "/opt/airflow/dags/load.py", line 7, in extract',
        ]
    )
    assert file_references(text, CONFIG) == ["exports/2026/orders.csv", "exports/clients.csv"]


def storage(objects: dict[str, bytes], seen: list[httpx.Request]) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.method == "GET"
        assert request.headers["authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKREAD/")
        if request.url.params.get("list-type") == "2":
            return httpx.Response(200, text="<ListBucketResult/>")
        key = request.url.path.removeprefix("/acme-landing/")
        if key == "exports/interdit.csv":
            return httpx.Response(403)
        if key not in objects:
            return httpx.Response(404)
        # Serveur qui ignore l'en-tête Range : la lecture est quand même bornée.
        return httpx.Response(200, content=objects[key])

    return httpx.MockTransport(handle)


async def test_only_the_first_bytes_of_existing_files_are_read() -> None:
    seen: list[httpx.Request] = []
    big = b"x" * (MAX_FILE_BYTES + 10)
    source = S3FileSource(
        CONFIG, "secret", storage({"exports/orders.csv": LATIN, "exports/big.csv": big}, seen)
    )

    found = await source.read(
        ["exports/orders.csv", "exports/absent.csv", "exports/big.csv", "prive/paie.csv"]
    )

    assert found == {"orders.csv": LATIN, "big.csv": big[:MAX_FILE_BYTES]}
    assert [r.url.path for r in seen] == [
        "/acme-landing/exports/orders.csv",
        "/acme-landing/exports/absent.csv",
        "/acme-landing/exports/big.csv",
    ]
    assert seen[0].headers["range"] == f"bytes=0-{MAX_FILE_BYTES - 1}"
    with pytest.raises(FileSourceError, match="403"):
        await source.read(["exports/interdit.csv"])
    await source.check()
    assert seen[-1].url.params["prefix"] == "exports/"


class Repo:
    async def load(self, tenant_id: UUID, pipeline: Pipeline) -> Workspace:
        return Workspace(
            {
                "dags/load_orders.py": (
                    "import pandas as pd\n\n\ndef extract(path):\n"
                    '    return pd.read_csv(path, sep=";", encoding="utf-8")\n'
                )
            }
        )


LOGS = "\n".join(
    [
        "[2026-10-24] INFO - Lecture de s3://acme-landing/exports/orders.csv",
        "Traceback (most recent call last):",
        '  File "/opt/airflow/dags/load_orders.py", line 5, in extract',
        '    return pd.read_csv(path, sep=";", encoding="utf-8")',
        "UnicodeDecodeError: 'utf-8' codec can't decode byte 0xe9 in position 21: invalid continuation byte",
    ]
)


async def test_agent_reads_the_cited_file_in_the_source(db: Database) -> None:
    created = await make_tenant(db)
    tid, actor = created.tenant.id, Actor(type="user", id=created.owner.id)
    store = SecretStore(db, LocalKeyProvider(os.urandom(32)))
    connector = await service.create_connector(
        db, store, tid, actor, kind="s3", name="Dépôt", config=CONFIG.model_dump(),
        secret="secret",
    )  # fmt: skip
    event = RunEvent.model_validate(
        {
            "pipeline": {"external_id": "orders", "orchestrator": "airflow"},
            "run": {"external_id": secrets.token_hex(4)},
            "logs": LOGS,
        }
    )
    result = await detection.ingest_run(db, tid, Actor(type="system"), event)
    assert result.incident_id is not None and result.pipeline_id is not None
    await service.attach_source(db, tid, actor, result.pipeline_id, connector.id)
    await diagnosis.qualify_incident(db, tid, result.incident_id)

    seen: list[httpx.Request] = []
    transport = storage({"exports/orders.csv": LATIN}, seen)

    async def file_reader(pipeline_id: UUID, text: str) -> dict[str, bytes]:
        return await service.fetch_files(
            db, store, tid, pipeline_id, text,
            files=lambda config, secret: S3FileSource(config, secret, transport),
        )  # fmt: skip

    fixed = await repair.fix_step(db, tid, result.incident_id, Repo(), file_reader=file_reader)

    assert fixed.outcome == "proposed" and fixed.fix is not None
    assert fixed.fix.rule_id == "fix.declare_file_encoding"
    tested = await verify.test_step(db, tid, result.incident_id, LocalRunner(timeout=60))
    assert tested.outcome == "passed" and tested.report is not None
    assert tested.report.inputs == {"orders.csv": {"bytes": len(LATIN)}}
    health = await service.check_connector(
        db, store, tid, connector.id, files=lambda c, s: S3FileSource(c, s, transport)
    )
    assert health == "ok"
