from app.domain.models import DiarizationMode
from app.domain.resource_policy import decide


def test_high_memory_uses_large_v3():
    d = decide(available_memory_gb=10.0)
    assert d.stt_model == "large-v3-q5_0"
    assert d.diarization_mode == DiarizationMode.REGISTRY_FINALIZE


def test_mid_memory_uses_small():
    d = decide(available_memory_gb=6.0)
    assert d.stt_model == "small-q5_0"
    assert d.diarization_mode == DiarizationMode.REGISTRY_FINALIZE


def test_low_memory_skips_finalize():
    d = decide(available_memory_gb=4.0)
    assert d.stt_model == "base-q5_0"
    assert d.diarization_mode == DiarizationMode.REGISTRY


def test_very_low_memory_disables_diarization():
    d = decide(available_memory_gb=2.0)
    assert d.stt_model == "base-q5_0"
    assert d.diarization_mode == DiarizationMode.DISABLED
