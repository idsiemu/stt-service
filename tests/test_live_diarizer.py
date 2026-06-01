from __future__ import annotations

from pathlib import Path

import numpy as np
import torch

from app.diarization import live
from app.diarization.live import PyannoteLiveDiarizer


class _FakeAudio:
    def crop(self, file, segment, *, duration, mode):  # noqa: ANN001, ARG002
        return torch.ones(1, int(duration * 16000)), 16000


class _FakeEmbedding:
    min_num_samples = 400
    sample_rate = 16000

    def __call__(self, waveform, masks=None):  # noqa: ANN001, ARG002
        assert waveform.ndim == 3
        return np.arange(256, dtype=np.float32).reshape(1, 256)


class _FakePipeline:
    _audio = _FakeAudio()
    _embedding = _FakeEmbedding()


def test_pyannote_live_uses_pipeline_internal_speaker_embedding(monkeypatch, tmp_path):
    """The diarizer must use the speaker embedding model already loaded by the diarization pipeline."""
    fallback_called = False

    def fake_fallback(wav_path: Path, *, start_sec: float, end_sec: float, dim: int = 192):
        nonlocal fallback_called
        fallback_called = True
        return np.zeros(dim, dtype=np.float32)

    diarizer = PyannoteLiveDiarizer.__new__(PyannoteLiveDiarizer)
    diarizer.hf_token = "test-token"
    diarizer._pipeline = _FakePipeline()
    diarizer._embedding_inference = None
    diarizer._embedding_load_failed = False
    diarizer.dim = 192
    monkeypatch.setattr(live, "_fallback_acoustic_vector", fake_fallback)

    vector = diarizer._extract_embedding(tmp_path / "chunk.wav", start_sec=1.0, end_sec=3.0, label="SPEAKER_00")

    assert vector.shape == (256,)
    assert np.isclose(np.linalg.norm(vector), 1.0)
    assert diarizer.dim == 256
    assert fallback_called is False
