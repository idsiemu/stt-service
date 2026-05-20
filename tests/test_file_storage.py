import pytest

from app.api.errors import ApiError
from app.storage.files import raw_chunk_path, validate_recording_id, write_chunk_bytes


def test_validate_recording_id_accepts_valid():
    validate_recording_id("meeting-20260518-001")
    validate_recording_id("abc_123")


@pytest.mark.parametrize("bad", ["", "../etc/passwd", "foo/bar", " spaces ", "a" * 100, "/", "."])
def test_validate_recording_id_rejects_bad(bad):
    with pytest.raises(ApiError) as exc:
        validate_recording_id(bad)
    assert exc.value.error_code == "INVALID_RECORDING_ID"


def test_raw_chunk_path_format(tmp_path, monkeypatch):
    from app.settings import reset_settings_cache

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    reset_settings_cache()
    p = raw_chunk_path("rec-1", 7, "wav")
    assert p.name == "chunk-000007.wav"
    assert "rec-1" in str(p)


def test_size_limit_enforced(tmp_path):
    p = tmp_path / "x.bin"
    with pytest.raises(ApiError) as exc:
        write_chunk_bytes(p, b"x" * 1024, max_bytes=10)
    assert exc.value.error_code == "PAYLOAD_TOO_LARGE"
