from __future__ import annotations

from app.storage.db import session_scope
from app.storage.orm import LlmConnection


def _register_and_auth(client, email: str = "llm@example.com") -> tuple[str, str]:
    resp = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "secret-pass-123", "password_confirm": "secret-pass-123"},
    )
    assert resp.status_code == 201, resp.json()
    body = resp.json()
    return body["user_id"], body["access_token"]


def test_user_can_bind_list_and_delete_codex_llm_connection(client, monkeypatch):
    monkeypatch.setenv("LLM_TOKEN_ENCRYPTION_KEY", "test-encryption-key")
    user_id, token = _register_and_auth(client)

    bind = client.post(
        "/api/v1/llm-connections/codex",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "account_email": "codex-user@example.com",
            "model": "gpt-5-codex",
            "access_token": "access-token-secret",
            "refresh_token": "refresh-token-secret",
            "scopes": ["codex", "chatgpt"],
        },
    )
    assert bind.status_code == 201, bind.json()
    connection_id = bind.json()["connection_id"]
    assert bind.json()["provider"] == "codex"
    assert "access_token" not in bind.json()
    assert "refresh_token" not in bind.json()

    listing = client.get(
        "/api/v1/llm-connections",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert listing.status_code == 200
    assert listing.json()["connections"][0]["connection_id"] == connection_id
    assert "access_token" not in listing.text
    assert "refresh-token-secret" not in listing.text

    with session_scope() as session:
        conn = session.get(LlmConnection, connection_id)
        assert conn is not None
        assert conn.user_id == user_id
        assert conn.encrypted_access_token != "access-token-secret"
        assert conn.encrypted_refresh_token != "refresh-token-secret"
        assert conn.account_email == "codex-user@example.com"

    delete = client.delete(
        f"/api/v1/llm-connections/{connection_id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert delete.status_code == 204

    after = client.get(
        "/api/v1/llm-connections",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert after.status_code == 200
    assert after.json()["connections"] == []


def test_user_cannot_delete_other_users_llm_connection(client, monkeypatch):
    monkeypatch.setenv("LLM_TOKEN_ENCRYPTION_KEY", "test-encryption-key")
    _, token_a = _register_and_auth(client, "a@example.com")
    _, token_b = _register_and_auth(client, "b@example.com")

    bind = client.post(
        "/api/v1/llm-connections/codex",
        headers={"Authorization": f"Bearer {token_a}"},
        json={
            "account_email": "codex-a@example.com",
            "model": "gpt-5-codex",
            "access_token": "a-access",
            "refresh_token": "a-refresh",
        },
    )
    assert bind.status_code == 201, bind.json()

    resp = client.delete(
        f"/api/v1/llm-connections/{bind.json()['connection_id']}",
        headers={"Authorization": f"Bearer {token_b}"},
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["error_code"] == "LLM_CONNECTION_NOT_FOUND"
