from __future__ import annotations

from app.security.crypto import decrypt_secret
from app.settings import get_settings
from app.storage.db import session_scope
from app.storage.orm import LlmConnection, OAuthDeviceFlow


class _MockResponse:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class _MockCodexHttpClient:
    posts: list[tuple[str, dict | None, dict | None]] = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def post(self, url: str, *, json: dict | None = None, data: dict | None = None, headers=None):
        self.__class__.posts.append((url, json, data))
        if url.endswith("/api/accounts/deviceauth/usercode"):
            return _MockResponse(
                200,
                {
                    "user_code": "ABCD-EFGH",
                    "device_auth_id": "device-auth-secret",
                    "interval": 5,
                    "expires_in": 900,
                },
            )
        if url.endswith("/api/accounts/deviceauth/token"):
            return _MockResponse(
                200,
                {
                    "authorization_code": "authorization-code-secret",
                    "code_verifier": "code-verifier-secret",
                },
            )
        if url.endswith("/oauth/token"):
            return _MockResponse(
                200,
                {
                    "access_token": "access-token-secret",
                    "refresh_token": "refresh-token-secret",
                    "expires_in": 3600,
                },
            )
        raise AssertionError(f"unexpected URL: {url}")


def _register_and_auth(client, email: str) -> tuple[str, str]:
    resp = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "secret-pass-123", "password_confirm": "secret-pass-123"},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return body["user_id"], body["access_token"]


def test_codex_device_start_returns_user_code_without_touching_hermes(client, monkeypatch):
    monkeypatch.setenv("LLM_TOKEN_ENCRYPTION_KEY", "test-encryption-key")
    monkeypatch.setattr("app.api.llm_connections.httpx.Client", _MockCodexHttpClient)
    _MockCodexHttpClient.posts = []
    user_id, token = _register_and_auth(client, "device-start@example.com")

    resp = client.post(
        "/api/v1/llm-connections/codex/device/start",
        headers={"Authorization": f"Bearer {token}"},
        json={"model": "gpt-5-codex"},
    )

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["verificationUri"] == "https://auth.openai.com/codex/device"
    assert body["userCode"] == "ABCD-EFGH"
    assert body["expiresIn"] == 900
    assert body["interval"] == 5
    assert body["status"] == "pending"
    assert body["deviceSessionId"].startswith("devsess_")
    assert "device_auth_id" not in resp.text
    assert "device-auth-secret" not in resp.text
    assert "access_token" not in resp.text
    assert "refresh_token" not in resp.text

    assert _MockCodexHttpClient.posts[0][0] == "https://auth.openai.com/api/accounts/deviceauth/usercode"
    assert _MockCodexHttpClient.posts[0][1] == {"client_id": "app_EMoamEEZ73f0CkXaXp7hrann"}

    with session_scope() as session:
        flow = session.get(OAuthDeviceFlow, body["deviceSessionId"])
        assert flow is not None
        assert flow.user_id == user_id
        assert flow.provider == "codex"
        assert flow.status == "pending"
        assert flow.user_code == "ABCD-EFGH"
        assert flow.verification_uri == "https://auth.openai.com/codex/device"
        assert flow.encrypted_device_auth_id != "device-auth-secret"
        assert decrypt_secret(flow.encrypted_device_auth_id, get_settings().llm_token_encryption_key) == "device-auth-secret"


def test_codex_device_status_connects_and_stores_tokens_for_current_user(client, monkeypatch):
    monkeypatch.setenv("LLM_TOKEN_ENCRYPTION_KEY", "test-encryption-key")
    monkeypatch.setattr("app.api.llm_connections.httpx.Client", _MockCodexHttpClient)
    _MockCodexHttpClient.posts = []
    user_id, token = _register_and_auth(client, "device-status@example.com")

    start = client.post(
        "/api/v1/llm-connections/codex/device/start",
        headers={"Authorization": f"Bearer {token}"},
        json={"model": "gpt-5-codex"},
    )
    assert start.status_code == 201, start.text
    device_session_id = start.json()["deviceSessionId"]

    resp = client.get(
        f"/api/v1/llm-connections/codex/device/status/{device_session_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "connected"
    assert body["connectionId"].startswith("llmconn_")
    assert body["provider"] == "codex"
    assert body["model"] == "gpt-5-codex"
    assert "access-token-secret" not in resp.text
    assert "refresh-token-secret" not in resp.text

    poll_call = [call for call in _MockCodexHttpClient.posts if call[0].endswith("/deviceauth/token")][0]
    assert poll_call[1] == {"device_auth_id": "device-auth-secret", "user_code": "ABCD-EFGH"}

    token_call = [call for call in _MockCodexHttpClient.posts if call[0].endswith("/oauth/token")][0]
    assert token_call[2]["grant_type"] == "authorization_code"
    assert token_call[2]["code"] == "authorization-code-secret"
    assert token_call[2]["code_verifier"] == "code-verifier-secret"
    assert token_call[2]["redirect_uri"] == "https://auth.openai.com/deviceauth/callback"

    with session_scope() as session:
        flow = session.get(OAuthDeviceFlow, device_session_id)
        assert flow is not None
        assert flow.status == "connected"
        assert flow.completed_at is not None
        assert flow.llm_connection_id == body["connectionId"]

        conn = session.get(LlmConnection, body["connectionId"])
        assert conn is not None
        assert conn.user_id == user_id
        assert conn.provider == "codex"
        assert conn.status == "connected"
        assert conn.encrypted_access_token != "access-token-secret"
        assert conn.encrypted_refresh_token != "refresh-token-secret"
        assert decrypt_secret(conn.encrypted_access_token, get_settings().llm_token_encryption_key) == "access-token-secret"
        assert decrypt_secret(conn.encrypted_refresh_token, get_settings().llm_token_encryption_key) == "refresh-token-secret"


def test_user_cannot_poll_other_users_codex_device_session(client, monkeypatch):
    monkeypatch.setenv("LLM_TOKEN_ENCRYPTION_KEY", "test-encryption-key")
    monkeypatch.setattr("app.api.llm_connections.httpx.Client", _MockCodexHttpClient)
    _, token_a = _register_and_auth(client, "device-a@example.com")
    _, token_b = _register_and_auth(client, "device-b@example.com")

    start = client.post(
        "/api/v1/llm-connections/codex/device/start",
        headers={"Authorization": f"Bearer {token_a}"},
        json={},
    )
    assert start.status_code == 201, start.text

    resp = client.get(
        f"/api/v1/llm-connections/codex/device/status/{start.json()['deviceSessionId']}",
        headers={"Authorization": f"Bearer {token_b}"},
    )

    assert resp.status_code == 404
    assert resp.json()["error"]["error_code"] == "OAUTH_DEVICE_FLOW_NOT_FOUND"
