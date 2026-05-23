from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app
from app.security.passwords import verify_password
from app.storage.db import session_scope
from app.storage.orm import Recording, UserAccount


def test_register_login_and_use_jwt_for_recording_upload(client):
    register = client.post(
        "/api/v1/auth/register",
        json={
            "email": "user@example.com",
            "password": "secret-pass-123",
            "password_confirm": "secret-pass-123",
        },
    )
    assert register.status_code == 201, register.json()
    token = register.json()["access_token"]
    assert token.count(".") == 2

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "user@example.com", "password": "secret-pass-123"},
    )
    assert login.status_code == 200, login.json()
    login_token = login.json()["access_token"]

    upload = client.post(
        "/api/v1/recordings/auth-meeting/chunks",
        headers={"Authorization": f"Bearer {login_token}"},
        data={"chunk_index": "0", "duration_sec": "10", "overlap_sec": "0"},
        files={"audio": ("audio.wav", b"RIFF....fakewav", "audio/wav")},
    )
    assert upload.status_code == 202, upload.json()

    with session_scope() as session:
        user = session.get(UserAccount, register.json()["user_id"])
        assert user is not None
        assert user.email == "user@example.com"
        assert user.password_hash != "secret-pass-123"
        assert verify_password("secret-pass-123", user.password_hash)
        rec = session.get(Recording, "auth-meeting")
        assert rec is not None
        assert rec.user_id == user.id


def test_register_rejects_password_mismatch(client):
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "user@example.com",
            "password": "secret-pass-123",
            "password_confirm": "different-pass",
        },
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["error_code"] == "PASSWORD_MISMATCH"


def test_protected_api_requires_jwt(client):
    raw_client = TestClient(create_app())
    resp = raw_client.get("/api/v1/recordings/missing-recording")
    assert resp.status_code == 401
    assert resp.json()["error"]["error_code"] == "AUTH_REQUIRED"
