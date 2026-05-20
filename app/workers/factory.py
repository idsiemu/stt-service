from __future__ import annotations

from pathlib import Path

from app.diarization.base import EmbeddingEngine
from app.diarization.mock import MockEmbeddingEngine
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


def get_embedding_engine() -> EmbeddingEngine:
    # Real ECAPA-TDNN / pyannote/embedding is deferred until user approval.
    # MVP defaults to the deterministic mock so the pipeline is testable end-to-end.
    return MockEmbeddingEngine()
