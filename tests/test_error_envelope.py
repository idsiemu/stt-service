def test_error_envelope_on_validation(client):
    # Missing required form fields → 422 with our envelope
    resp = client.post("/api/v1/recordings/test/chunks", data={})
    assert resp.status_code == 422
    body = resp.json()
    assert "error" in body
    assert body["error"]["error_code"] == "VALIDATION_ERROR"
    assert "request_id" in body["error"]


def test_request_id_echoed(client):
    rid = "9f3a-test-request"
    resp = client.get("/healthz", headers={"X-Request-Id": rid})
    assert resp.status_code == 200
    assert resp.headers.get("X-Request-Id") == rid


def test_not_found_envelope(client):
    resp = client.get("/api/v1/recordings/does-not-exist")
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["error_code"] == "RECORDING_NOT_FOUND"
