from __future__ import annotations

from app.storage.db import session_scope
from app.storage.orm import MeetingSummary, Recording, Segment


def _register(client, email: str) -> tuple[str, str]:
    resp = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "secret-pass-123", "password_confirm": "secret-pass-123"},
    )
    assert resp.status_code == 201, resp.json()
    body = resp.json()
    return body["user_id"], body["access_token"]


def _bind_codex(client, token: str) -> str:
    resp = client.post(
        "/api/v1/llm-connections/codex",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "account_email": "codex@example.com",
            "model": "gpt-5-codex",
            "access_token": "access-secret",
            "refresh_token": "refresh-secret",
        },
    )
    assert resp.status_code == 201, resp.json()
    return resp.json()["connection_id"]


def test_summary_request_uses_user_owned_recording_and_connection(client):
    user_id, token = _register(client, "summary@example.com")
    connection_id = _bind_codex(client, token)
    with session_scope() as session:
        session.add(Recording(recording_id="summary-rec", user_id=user_id, status="completed"))
        session.add(
            Segment(
                recording_id="summary-rec",
                user_id=user_id,
                chunk_index=0,
                start_sec=0,
                end_sec=3,
                text="오늘은 예산과 다음 일정에 대해 논의했습니다.",
                speaker="spk_01",
            )
        )

    resp = client.post(
        "/api/v1/recordings/summary-rec/summary",
        headers={"Authorization": f"Bearer {token}"},
        json={"llmConnectionId": connection_id, "summaryType": "meeting_minutes"},
    )
    assert resp.status_code == 201, resp.json()
    body = resp.json()
    assert body["recordingId"] == "summary-rec"
    assert body["llmConnectionId"] == connection_id
    assert "오늘은 예산" in body["markdown"]

    with session_scope() as session:
        saved = session.get(MeetingSummary, body["summaryId"])
        assert saved is not None
        assert saved.user_id == user_id
        assert saved.llm_connection_id == connection_id


def test_summary_rejects_other_users_llm_connection(client):
    user_a, token_a = _register(client, "summary-a@example.com")
    _, token_b = _register(client, "summary-b@example.com")
    connection_b = _bind_codex(client, token_b)
    with session_scope() as session:
        session.add(Recording(recording_id="summary-other", user_id=user_a, status="completed"))
        session.add(
            Segment(
                recording_id="summary-other",
                user_id=user_a,
                chunk_index=0,
                start_sec=0,
                end_sec=3,
                text="A user transcript",
                speaker="spk_01",
            )
        )

    resp = client.post(
        "/api/v1/recordings/summary-other/summary",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"llmConnectionId": connection_b, "summaryType": "meeting_minutes"},
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["error_code"] == "LLM_CONNECTION_NOT_FOUND"
