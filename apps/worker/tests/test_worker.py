from fastapi.testclient import TestClient

from autorepair_worker.functions import functions
from autorepair_worker.main import app


def test_health() -> None:
    assert TestClient(app).get("/health").json() == {"status": "ok"}


def test_functions_registered() -> None:
    assert [fn.id for fn in functions] == [
        "autorepair-worker-ping",
        "autorepair-worker-handle-incident",
        "autorepair-worker-rollback-fix",
        "autorepair-worker-relaunch-pipeline",
        "autorepair-worker-poll-orchestrators",
        "autorepair-worker-check-data-contracts",
        "autorepair-worker-run-bench",
        "autorepair-worker-dispatch-notifications",
        "autorepair-worker-dispatch-webhooks",
        "autorepair-worker-purge-expired-data",
        "autorepair-worker-erase-deleted-tenants",
        "autorepair-worker-archive-audit-log",
        "autorepair-worker-embed-memories",
        "autorepair-worker-resume-stalled-incidents",
    ]


def test_inngest_endpoint_mounted() -> None:
    assert TestClient(app).get("/api/inngest").status_code == 200
