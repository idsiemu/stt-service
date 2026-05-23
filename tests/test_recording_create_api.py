from app.storage.db import session_scope
from app.storage.orm import Recording


def test_create_recording_returns_new_recording_id(client):
    resp = client.post("/api/v1/recordings")

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["recording_id"]
    assert body["status"] == "created"
    assert body["request_id"]

    with session_scope() as session:
        rec = session.get(Recording, body["recording_id"])
        assert rec is not None
        assert rec.status == "created"
        assert rec.user_id is not None


def test_create_recording_id_can_be_used_for_chunk_upload(client):
    created = client.post("/api/v1/recordings")
    assert created.status_code == 201, created.text
    recording_id = created.json()["recording_id"]

    resp = client.post(
        f"/api/v1/recordings/{recording_id}/chunks",
        data={"chunk_index": "0", "duration_sec": "10", "overlap_sec": "0"},
        files={"audio": ("audio.wav", b"RIFF....fakewav", "audio/wav")},
    )

    assert resp.status_code == 202, resp.text
    assert resp.json()["recording_id"] == recording_id

    with session_scope() as session:
        rec = session.get(Recording, recording_id)
        assert rec is not None
        assert rec.status == "receiving"
