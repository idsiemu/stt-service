from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app


def test_healthz_remains_public():
    client = TestClient(create_app())

    resp = client.get("/healthz")

    assert resp.status_code == 200


def test_api_routes_require_bearer_jwt():
    client = TestClient(create_app())

    resp = client.get("/api/v1/recordings/missing-recording")

    assert resp.status_code == 401
    body = resp.json()
    assert body["error"]["error_code"] == "AUTH_REQUIRED"


def test_api_routes_reject_wrong_bearer_jwt():
    client = TestClient(create_app())

    resp = client.get(
        "/api/v1/recordings/missing-recording",
        headers={"Authorization": "Bearer wrong-token"},
    )

    assert resp.status_code == 403
    body = resp.json()
    assert body["error"]["error_code"] == "AUTH_INVALID"


def test_api_routes_accept_valid_jwt(client):
    resp = client.get("/api/v1/recordings/missing-recording")

    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["error_code"] == "RECORDING_NOT_FOUND"
