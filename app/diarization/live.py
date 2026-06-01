from __future__ import annotations

import hashlib
import logging
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class LiveDiarizationTurn:
    start_sec: float
    end_sec: float
    speaker_label: str
    embedding: np.ndarray
    low_confidence: bool = False


class LiveDiarizer(Protocol):
    name: str
    dim: int

    def diarize(self, wav_path: Path) -> list[LiveDiarizationTurn]:
        ...


class PyannoteLiveDiarizer:
    """Run pyannote diarization on each live chunk and attach a voice vector per turn.

    pyannote SPEAKER_XX labels are local to each chunk, so callers must not persist
    them directly. The stable recording-level identity is produced by matching the
    returned embedding against the VoiceProfile registry.
    """

    name = "pyannote_live"
    dim = 192

    def __init__(self, hf_token: str) -> None:
        if not hf_token:
            raise RuntimeError("HF_TOKEN required for pyannote live diarization")
        self.hf_token = hf_token
        self._pipeline = None
        self._embedding_inference = None
        self._embedding_load_failed = False

    def _load_pipeline(self):
        if self._pipeline is None:
            try:
                from pyannote.audio import Pipeline  # type: ignore
            except ImportError as e:
                raise RuntimeError("pyannote.audio not installed") from e
            self._pipeline = Pipeline.from_pretrained(
                "pyannote/speaker-diarization-3.1",
                use_auth_token=self.hf_token,
            )
        return self._pipeline

    def _load_embedding_inference(self):
        if self._embedding_inference is not None or self._embedding_load_failed:
            return self._embedding_inference
        try:
            from pyannote.audio import Inference  # type: ignore

            self._embedding_inference = Inference(
                "pyannote/embedding",
                window="whole",
                use_auth_token=self.hf_token,
            )
        except Exception as exc:  # pragma: no cover - depends on HF gated model/runtime
            self._embedding_load_failed = True
            log.warning(
                "pyannote embedding model unavailable; using acoustic fallback vectors: %s",
                exc,
            )
        return self._embedding_inference

    def diarize(self, wav_path: Path) -> list[LiveDiarizationTurn]:
        pipeline = self._load_pipeline()
        annotation = pipeline(str(wav_path))
        turns: list[LiveDiarizationTurn] = []
        for turn, _, label in annotation.itertracks(yield_label=True):
            start = float(turn.start)
            end = float(turn.end)
            if end <= start:
                continue
            vector = self._extract_embedding(wav_path, start_sec=start, end_sec=end, label=str(label))
            turns.append(
                LiveDiarizationTurn(
                    start_sec=start,
                    end_sec=end,
                    speaker_label=str(label),
                    embedding=vector,
                    low_confidence=(end - start) < 0.35,
                )
            )
        return turns

    def _extract_embedding(self, wav_path: Path, *, start_sec: float, end_sec: float, label: str) -> np.ndarray:
        pipeline = self._load_pipeline()
        try:
            from pyannote.core import Segment as PyannoteSegment  # type: ignore

            embedding_model = pipeline._embedding
            audio = pipeline._audio
            duration = max(
                end_sec - start_sec,
                float(embedding_model.min_num_samples) / float(embedding_model.sample_rate),
            )
            waveform, _sample_rate = audio.crop(
                str(wav_path),
                PyannoteSegment(start_sec, end_sec),
                duration=duration,
                mode="pad",
            )
            emb = embedding_model(waveform[None])
            arr = np.asarray(emb, dtype=np.float32)
            if arr.ndim > 1:
                arr = arr.mean(axis=0)
            arr = arr.reshape(-1).astype(np.float32)
            if arr.size > 0:
                self.dim = int(arr.shape[0])
                return _l2_normalize(arr)
        except Exception as exc:  # pragma: no cover - runtime-dependent
            log.warning("failed to extract pipeline speaker embedding for %s: %s", label, exc)
        return _fallback_acoustic_vector(wav_path, start_sec=start_sec, end_sec=end_sec)


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    if norm == 0:
        return vec.astype(np.float32)
    return (vec / norm).astype(np.float32)


def _fallback_acoustic_vector(wav_path: Path, *, start_sec: float, end_sec: float, dim: int = 192) -> np.ndarray:
    """Deterministic audio-derived fallback when the gated embedding model is unavailable.

    This is not as strong as a real speaker embedding, but it preserves the live
    vector/registry flow instead of falling back to one fake speaker or per-chunk
    pyannote labels.
    """
    samples, sample_rate = _read_wav_mono(wav_path)
    if samples.size == 0 or sample_rate <= 0:
        seed = hashlib.sha256(f"{wav_path}:{start_sec:.3f}:{end_sec:.3f}".encode()).digest()
        return _l2_normalize(np.resize(np.frombuffer(seed, dtype=np.uint8).astype(np.float32), dim))
    start = max(0, int(start_sec * sample_rate))
    end = min(samples.size, max(start + 1, int(end_sec * sample_rate)))
    window = samples[start:end].astype(np.float32)
    if window.size == 0:
        window = samples.astype(np.float32)
    window = window - float(np.mean(window))
    spectrum = np.abs(np.fft.rfft(window, n=1024)).astype(np.float32)
    if spectrum.size == 0:
        spectrum = np.zeros(1, dtype=np.float32)
    bins = np.array_split(spectrum, min(dim, spectrum.size))
    features = np.array([float(np.log1p(np.mean(b))) for b in bins], dtype=np.float32)
    if features.size < dim:
        stats = np.array(
            [
                float(np.mean(window)),
                float(np.std(window)),
                float(np.max(window)) if window.size else 0.0,
                float(np.min(window)) if window.size else 0.0,
            ],
            dtype=np.float32,
        )
        features = np.concatenate([features, np.resize(stats, dim - features.size)])
    return _l2_normalize(features[:dim])


def _read_wav_mono(wav_path: Path) -> tuple[np.ndarray, int]:
    try:
        with wave.open(str(wav_path), "rb") as wf:
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            sample_rate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
    except Exception:
        return np.array([], dtype=np.float32), 0

    if sample_width == 1:
        data = np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0
        scale = 128.0
    elif sample_width == 2:
        data = np.frombuffer(frames, dtype=np.int16).astype(np.float32)
        scale = 32768.0
    elif sample_width == 4:
        data = np.frombuffer(frames, dtype=np.int32).astype(np.float32)
        scale = 2147483648.0
    else:
        return np.array([], dtype=np.float32), 0

    if channels > 1 and data.size >= channels:
        data = data.reshape(-1, channels).mean(axis=1)
    return (data / scale).astype(np.float32), sample_rate
