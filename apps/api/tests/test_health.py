from fastapi.testclient import TestClient

from autorepair_api.main import app


def test_health() -> None:
    response = TestClient(app).get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_openapi_exposes_health() -> None:
    assert "/health" in app.openapi()["paths"]
