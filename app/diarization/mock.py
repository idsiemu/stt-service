from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

from app.diarization.base import EmbeddingEngine, EmbeddingResult


class MockEmbeddingEngine(EmbeddingEngine):
    """Deterministic mock embedding: same (file content, time window) → same vector.

    Designed so tests can assert speaker continuity across chunks: if two slices
    contain identical bytes, they get identical embeddings.
    """

    name = "mock_embedding"
    dim = 16

    def __init__(self, dim: int = 16) -> None:
        self.dim = dim

    def extract(
        self,
        wav_path: Path,
        *,
        start_sec: float,
        end_sec: float,
    ) -> EmbeddingResult:
        duration = max(0.0, end_sec - start_sec)
        low_conf = duration < 1.0

        if wav_path.exists():
            content = wav_path.read_bytes()
        else:
            content = wav_path.name.encode()

        # Derive a deterministic seed from content + time window
        seed_material = hashlib.sha256(
            content + f"|{start_sec:.2f}|{end_sec:.2f}".encode()
        ).digest()
        seed = int.from_bytes(seed_material[:8], "little") & 0x7FFFFFFF
        rng = np.random.default_rng(seed)
        vec = rng.standard_normal(self.dim).astype(np.float32)
        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec = vec / norm
        return EmbeddingResult(vector=vec, low_confidence=low_conf)


class SingleSpeakerFallbackEmbeddingEngine(EmbeddingEngine):
    """Fallback when no real speaker embedding model is configured.

    Whisper-only live STT has no reliable per-speaker embedding. Returning a
    deterministic single-speaker vector is safer than minting a new fake speaker
    for every chunk, and keeps the speaker id stable until real diarization is
    available/finalized.
    """

    name = "single_speaker_fallback_embedding"
    dim = 16

    def __init__(self, dim: int = 16) -> None:
        self.dim = dim
        self._vector = fixed_embedding("single-speaker-fallback", dim=dim)

    def extract(
        self,
        wav_path: Path,  # noqa: ARG002
        *,
        start_sec: float,
        end_sec: float,
    ) -> EmbeddingResult:
        duration = max(0.0, end_sec - start_sec)
        return EmbeddingResult(vector=self._vector, low_confidence=duration < 1.0)


def fixed_embedding(label: str, dim: int = 16) -> np.ndarray:
    """For tests: stable vector keyed by a string label."""
    seed = int.from_bytes(hashlib.sha256(label.encode()).digest()[:8], "little") & 0x7FFFFFFF
    rng = np.random.default_rng(seed)
    v = rng.standard_normal(dim).astype(np.float32)
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v
