from __future__ import annotations

from pathlib import Path

from app.diarization.base import EmbeddingEngine
from app.diarization.live import LiveDiarizer, PyannoteLiveDiarizer
from app.diarization.mock import MockEmbeddingEngine, SingleSpeakerFallbackEmbeddingEngine
from app.settings import get_settings
from app.stt.base import SttEngine
from app.stt.mock import MockSttEngine


def get_stt_engine() -> SttEngine:
    settings = get_settings()
    if not settings.whisper_cpp_bin or not settings.whisper_model_dir:
        return MockSttEngine()
    from app.stt.whisper_cpp import WhisperCppEngine

    return WhisperCppEngine(
        binary=settings.whisper_cpp_bin,
        model_dir=Path(settings.whisper_model_dir),
    )


_live_diarizer: LiveDiarizer | None = None


def get_live_diarizer() -> LiveDiarizer | None:
    """Return live pyannote diarizer for per-chunk speaker vectors when configured."""
    global _live_diarizer
    settings = get_settings()
    if settings.testing or not settings.hf_token:
        return None
    if _live_diarizer is None:
        _live_diarizer = PyannoteLiveDiarizer(hf_token=settings.hf_token)
    return _live_diarizer


def reset_live_diarizer() -> None:
    global _live_diarizer
    _live_diarizer = None


def get_embedding_engine() -> EmbeddingEngine:
    # Legacy fallback path used only when live diarization is disabled/unavailable
    # or does not overlap a given STT segment.
    if get_settings().testing:
        return MockEmbeddingEngine()
    return SingleSpeakerFallbackEmbeddingEngine()
