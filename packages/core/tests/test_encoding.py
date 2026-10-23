# ruff: noqa: E501
"""Correctif d'encodage (F-14) : détection sur les octets reçus, appel visé par la trace,
preuve par décodage en sandbox (F-18), de l'événement reçu jusqu'au rapport."""

import base64
import secrets
from uuid import UUID

import pytest
from core_factories import make_tenant
from pydantic import ValidationError

from autorepair_core.agent import diagnosis, repair, verify
from autorepair_core.agent.qualify import qualify
from autorepair_core.db import Database
from autorepair_core.detection import service as detection
from autorepair_core.detection.extract import extract
from autorepair_core.detection.models import RunEvent
from autorepair_core.fixes import catalogue
from autorepair_core.fixes.encoding import detect_encoding, only_encoding_changed
from autorepair_core.fixes.models import FixContext, FixForm
from autorepair_core.fixes.workspace import Workspace
from autorepair_core.pipelines import Pipeline
from autorepair_core.sandbox import runner_script
from autorepair_core.sandbox.job import UnsupportedJobError, build_job
from autorepair_core.sandbox.runners import LocalRunner
from autorepair_core.tenancy.models import Actor

CSV = "order_id;client;ville\r\n1;Hélène;Besançon\r\n2;Cédric N\u2019Diaye;Évry\r\n"
LATIN = CSV.encode("cp1252")
LOADER = """\
import pandas as pd

REFERENTIAL = pd.read_csv("/data/ref/cities.csv", encoding="utf-8")


def extract(path):
    df = pd.read_csv(
        path,
        sep=";",
        encoding="utf-8",
    )
    return df
"""
LOGS = "\n".join(
    [
        "Traceback (most recent call last):",
        '  File "/opt/airflow/dags/load_orders.py", line 7, in extract',
        "    df = pd.read_csv(",
        '  File "/usr/lib/python3.12/site-packages/pandas/io/parsers/readers.py", line 1026, in read_csv',
        "    return _read(filepath_or_buffer, kwds)",
        "UnicodeDecodeError: 'utf-8' codec can't decode byte 0xe9 in position 26: invalid continuation byte",
    ]
)


def test_detection_abstains_when_in_doubt() -> None:
    assert detect_encoding(LATIN) == "cp1252"
    assert detect_encoding(CSV.encode("utf-8")) is None
    assert detect_encoding(CSV.encode("utf-16")) == "utf-16"
    # Moitié UTF-8, moitié Windows-1252 : aucune lecture unique n'est juste.
    assert detect_encoding(CSV.encode("utf-8") + CSV.encode("cp1252")) is None
    # Un fichier binaire n'est pas un fichier texte mal encodé.
    assert detect_encoding(b"\x00\x01\xe9\x02") is None
    assert detect_encoding(b"\x81abc") is None


def test_only_the_declared_encoding_may_change() -> None:
    before = 'pd.read_csv(path, encoding="utf-8")'
    assert only_encoding_changed(before, 'pd.read_csv(path, encoding="cp1252")', "cp1252")
    assert not only_encoding_changed(before, before, "cp1252")
    assert not only_encoding_changed(before, 'pd.read_csv(path, encoding="ascii")', "cp1252")
    assert not only_encoding_changed(
        before, 'pd.read_csv(path, encoding="cp1252"); os.remove(path)', "cp1252"
    )
    sql = "COPY t FROM STDIN WITH (FORMAT csv, ENCODING 'UTF8')"
    assert only_encoding_changed(sql, sql.replace("'UTF8'", "'WIN1252'"), "cp1252")
    # Un nom valable pour PostgreSQL mais inconnu de Python ferait échouer le code corrigé.
    assert not only_encoding_changed(before, 'pd.read_csv(path, encoding="WIN1252")', "cp1252")
    assert not only_encoding_changed(sql, sql.replace("'UTF8'", "'cp1252'"), "cp1252")


def test_qualified_exception_names_are_extracted() -> None:
    error = extract(
        logs="\n".join(
            [
                "Traceback (most recent call last):",
                '  File "/opt/airflow/dags/load.py", line 3, in load',
                "    copy.write(data)",
                'psycopg.errors.CharacterNotInRepertoire: invalid byte sequence for encoding "UTF8": 0xe9 0x74',
                "CONTEXT:  COPY stg_orders, line 2",
            ]
        )
    )
    assert error.error_type == "psycopg.errors.CharacterNotInRepertoire"
    assert error.message.startswith("invalid byte sequence")
    assert error.traceback is not None and "load.py" in error.traceback


def _problem(logs: str = LOGS) -> catalogue.Problem:
    error = extract(logs=logs)
    q = qualify(error_type=error.error_type, message=error.message, traceback=error.traceback)
    assert (q.category, q.subcategory) == ("encoding", "invalid_bytes")
    return catalogue.Problem(q.category, q.subcategory, q.evidence, q.confidence)


def test_the_call_named_by_the_traceback_is_fixed() -> None:
    workspace = Workspace({"dags/load_orders.py": LOADER})
    proposal = catalogue.propose(_problem(), workspace, FixContext(files={"orders.csv": LATIN}))

    assert proposal is not None and proposal.rule_id == "fix.declare_file_encoding"
    [change] = proposal.changes
    # La lecture du référentiel, hors de la trace, garde son encodage.
    assert change.after == LOADER.replace('        encoding="utf-8",', '        encoding="cp1252",')
    assert proposal.parameters["encoding"] == "cp1252"


def test_the_rule_abstains_without_proof() -> None:
    workspace = Workspace({"dags/load_orders.py": LOADER})
    problem = _problem()
    # Sans fichier reçu, l'encodage n'est qu'une supposition.
    assert catalogue.propose(problem, workspace, FixContext()) is None
    mixed = {"orders.csv": CSV.encode("utf-8") + LATIN}
    assert catalogue.propose(problem, workspace, FixContext(files=mixed)) is None
    # Sans trace, deux lectures en UTF-8 : on ne devine pas laquelle corriger.
    untraced = catalogue.Problem(problem.category, problem.subcategory, {"encoding": "utf-8"}, 0.9)
    assert catalogue.propose(untraced, workspace, FixContext(files={"o.csv": LATIN})) is None


def test_decoding_proves_the_fix() -> None:
    before = 'pd.read_csv(path, encoding="utf-8")'
    changes = [{"path": "load.py", "before": before, "after": before.replace("utf-8", "cp1252")}]
    job = build_job(
        form=FixForm.CODE,
        changes=changes,
        parameters={"encoding": "cp1252", "source_encoding": "utf-8"},
        tables={},
        files={"orders.csv": LATIN},
    )
    report = runner_script.run_job(job)

    assert report["passed"]
    assert {c["name"]: c["passed"] for c in report["checks"]} == {
        "reproduction": True,
        "file_decodes": True,
        "no_control_chars": True,
        "consistent_columns": True,
    }
    after = report["outputs"]["after"]["orders.csv"]
    assert after["columns"] == ["order_id", "client", "ville"] and after["row_count"] == 2
    assert after["sample_rows"][1] == ["2", "Cédric N\u2019Diaye", "Évry"]

    # Un fichier déjà lisible en UTF-8 ne prouve rien.
    job["files"] = {"orders.csv": base64.b64encode(CSV.encode()).decode()}
    assert not runner_script.run_job(job)["passed"]


def test_a_fix_that_does_more_is_not_run() -> None:
    before = 'pd.read_csv(path, encoding="utf-8")'
    with pytest.raises(UnsupportedJobError):
        build_job(
            form=FixForm.CODE,
            changes=[{"path": "load.py", "before": before, "after": before + "\nimport os"}],
            parameters={"encoding": "cp1252"},
            tables={},
            files={"orders.csv": LATIN},
        )
    with pytest.raises(UnsupportedJobError):
        build_job(
            form=FixForm.CODE,
            changes=[
                {"path": "load.py", "before": before, "after": before.replace("utf-8", "cp1252")}
            ],
            parameters={"encoding": "cp1252"},
            tables={},
        )


def test_file_samples_are_bounded() -> None:
    base = {"pipeline": {"external_id": "p"}, "run": {"external_id": "r"}}
    with pytest.raises(ValidationError):
        RunEvent.model_validate(
            base | {"files": {"big.csv": {"content": base64.b64encode(b"x" * 1_048_577).decode()}}}
        )
    with pytest.raises(ValidationError):
        RunEvent.model_validate(
            base
            | {
                "files": {
                    f"f{i}.csv": {"content": base64.b64encode(b"x").decode()} for i in range(6)
                }
            }
        )


class Repo:
    async def load(self, tenant_id: UUID, pipeline: Pipeline) -> Workspace:
        return Workspace({"dags/load_orders.py": LOADER})


async def test_encoding_fix_from_webhook_to_report(db: Database) -> None:
    created = await make_tenant(db)
    tid = created.tenant.id
    event = RunEvent.model_validate(
        {
            "pipeline": {"external_id": "orders", "orchestrator": "airflow"},
            "run": {"external_id": secrets.token_hex(4)},
            "logs": LOGS,
            "files": {"orders.csv": {"content": base64.b64encode(LATIN).decode()}},
        }
    )
    result = await detection.ingest_run(db, tid, Actor(type="system"), event)
    assert result.incident_id is not None
    await diagnosis.qualify_incident(db, tid, result.incident_id)

    fixed = await repair.fix_step(db, tid, result.incident_id, Repo())
    assert fixed.outcome == "proposed"
    tested = await verify.test_step(db, tid, result.incident_id, LocalRunner(timeout=60))

    assert tested.outcome == "passed" and tested.report is not None
    assert tested.report.inputs == {"orders.csv": {"bytes": len(LATIN)}}
    assert tested.report.outputs["after"]["orders.csv"]["row_count"] == 2
