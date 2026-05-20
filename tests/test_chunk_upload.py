import io


def _audio_blob(content: bytes = b"RIFF....fakewav") -> tuple[str, io.BytesIO, str]:
    return ("audio.wav", io.BytesIO(content), "audio/wav")


def test_first_chunk_accepted(client):
    files = {"audio": _audio_blob()}
    data = {"chunk_index": "0", "duration_sec": "10", "overlap_sec": "0"}
    resp = client.post("/api/v1/recordings/meeting-1/chunks", data=data, files=files)
    assert resp.status_code == 202, resp.json()
    body = resp.json()
    assert body["recording_id"] == "meeting-1"
    assert body["chunk_index"] == 0
    assert body["status"] == "queued"


def test_duplicate_chunk_returns_409(client):
    data = {"chunk_index": "0", "duration_sec": "10", "overlap_sec": "0"}
    files1 = {"audio": _audio_blob()}
    r1 = client.post("/api/v1/recordings/meeting-2/chunks", data=data, files=files1)
    assert r1.status_code == 202
    files2 = {"audio": _audio_blob()}
    r2 = client.post("/api/v1/recordings/meeting-2/chunks", data=data, files=files2)
    assert r2.status_code == 409
    assert r2.json()["error"]["error_code"] == "DUPLICATE_CHUNK"


def test_invalid_overlap_rejected(client):
    files = {"audio": _audio_blob()}
    data = {"chunk_index": "1", "duration_sec": "10", "overlap_sec": "12"}
    resp = client.post("/api/v1/recordings/meeting-3/chunks", data=data, files=files)
    assert resp.status_code == 422
    assert resp.json()["error"]["error_code"] == "INVALID_OVERLAP"


def test_first_chunk_force_overlap_zero(client):
    files = {"audio": _audio_blob()}
    data = {"chunk_index": "0", "duration_sec": "10", "overlap_sec": "2"}
    resp = client.post("/api/v1/recordings/meeting-4/chunks", data=data, files=files)
    assert resp.status_code == 202


def test_invalid_recording_id_rejected(client):
    files = {"audio": _audio_blob()}
    data = {"chunk_index": "0", "duration_sec": "10", "overlap_sec": "0"}
    resp = client.post("/api/v1/recordings/../etc/chunks", data=data, files=files)
    assert resp.status_code in (404, 422)


def test_missing_audio_rejected(client):
    files = {"audio": ("empty.wav", io.BytesIO(b""), "audio/wav")}
    data = {"chunk_index": "0", "duration_sec": "10", "overlap_sec": "0"}
    resp = client.post("/api/v1/recordings/meeting-5/chunks", data=data, files=files)
    assert resp.status_code == 422
    assert resp.json()["error"]["error_code"] == "MISSING_AUDIO"


def test_idempotent_client_chunk_id(client):
    data = {
        "chunk_index": "0",
        "duration_sec": "10",
        "overlap_sec": "0",
        "client_chunk_id": "client-abc",
    }
    r1 = client.post("/api/v1/recordings/meeting-6/chunks", data=data, files={"audio": _audio_blob()})
    assert r1.status_code == 202
    r2 = client.post("/api/v1/recordings/meeting-6/chunks", data=data, files={"audio": _audio_blob()})
    assert r2.status_code == 202  # idempotent: returns existing chunk state
