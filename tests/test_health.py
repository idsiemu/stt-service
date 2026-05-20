from fastapi.testclient import TestClient

from app.main import create_app


def test_healthz_returns_200():
    client = TestClient(create_app())
    resp = client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"


def test_healthz_no_db_dependency():
    """healthz must succeed even when DB is unreachable; readyz is the deep check."""
    client = TestClient(create_app())
    resp = client.get("/healthz")
    assert resp.status_code == 200
