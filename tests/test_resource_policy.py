import pytest

from app.domain.models import DiarizationMode
from app.domain.resource_policy import decide
from app.settings import reset_settings_cache


@pytest.fixture(autouse=True)
def _no_model_dir_fallback(monkeypatch):
    monkeypatch.setenv("WHISPER_MODEL_DIR", "")
    reset_settings_cache()
    yield
    reset_settings_cache()


def test_high_memory_uses_large_v3():
    d = decide(available_memory_gb=10.0)
    assert d.stt_model == "large-v3-q5_0"
    assert d.diarization_mode == DiarizationMode.REGISTRY


def test_mid_memory_uses_small():
    d = decide(available_memory_gb=6.0)
    assert d.stt_model == "small-q5_0"
    assert d.diarization_mode == DiarizationMode.REGISTRY


def test_low_memory_skips_finalize():
    d = decide(available_memory_gb=4.0)
    assert d.stt_model == "base-q5_0"
    assert d.diarization_mode == DiarizationMode.REGISTRY


def test_very_low_memory_disables_diarization():
    d = decide(available_memory_gb=2.0)
    assert d.stt_model == "base-q5_0"
    assert d.diarization_mode == DiarizationMode.DISABLED


def test_falls_back_to_installed_default_model_when_tier_model_missing(tmp_path, monkeypatch):
    (tmp_path / "ggml-large-v3-q5_0.bin").write_bytes(b"model")
    monkeypatch.setenv("WHISPER_MODEL_DIR", str(tmp_path))
    monkeypatch.setenv("WHISPER_DEFAULT_MODEL", "large-v3-q5_0")
    reset_settings_cache()
    try:
        d = decide(available_memory_gb=4.0)
        assert d.stt_model == "large-v3-q5_0"
        assert "fallback to installed model large-v3-q5_0" in d.reason
    finally:
        reset_settings_cache()
