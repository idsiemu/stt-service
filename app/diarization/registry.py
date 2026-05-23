from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.settings import get_settings
from app.storage.orm import VoiceProfile


@dataclass
class MatchResult:
    speaker_id: str
    is_new: bool
    similarity: float


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom == 0:
        return 0.0
    return float(np.dot(a, b) / denom)


def _pack(vec: np.ndarray) -> bytes:
    return vec.astype(np.float32).tobytes()


def _unpack(blob: bytes, dim: int) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32, count=dim).copy()


def _next_speaker_seq(session: Session, recording_id: str) -> int:
    existing = session.scalars(
        select(VoiceProfile.speaker_id).where(VoiceProfile.recording_id == recording_id)
    ).all()
    return len(existing) + 1


def match_or_register(
    session: Session,
    *,
    recording_id: str,
    user_id: str | None = None,
    embedding: np.ndarray,
    threshold: float | None = None,
    ema_alpha: float | None = None,
) -> MatchResult:
    """Match an embedding to existing voice profiles in recording_id scope or register a new one.

    Updates the matched centroid via EMA. Returns the assigned speaker_id.
    """
    settings = get_settings()
    threshold = threshold if threshold is not None else settings.diarization_threshold
    ema_alpha = ema_alpha if ema_alpha is not None else settings.embedding_ema_alpha

    profiles = session.scalars(
        select(VoiceProfile).where(VoiceProfile.recording_id == recording_id)
    ).all()

    best: tuple[VoiceProfile, float] | None = None
    for p in profiles:
        centroid = _unpack(p.centroid, p.dim)
        sim = _cosine(embedding, centroid)
        if best is None or sim > best[1]:
            best = (p, sim)

    if best is not None and best[1] >= threshold:
        profile, sim = best
        new_centroid = (1 - ema_alpha) * _unpack(profile.centroid, profile.dim) + ema_alpha * embedding
        profile.centroid = _pack(new_centroid)
        profile.sample_count += 1
        session.flush()
        return MatchResult(speaker_id=profile.speaker_id, is_new=False, similarity=sim)

    seq = _next_speaker_seq(session, recording_id)
    speaker_id = f"spk_{recording_id}_{seq:02d}"
    profile = VoiceProfile(
        user_id=user_id,
        recording_id=recording_id,
        speaker_id=speaker_id,
        centroid=_pack(embedding),
        dim=int(embedding.shape[0]),
        sample_count=1,
    )
    session.add(profile)
    session.flush()
    return MatchResult(
        speaker_id=speaker_id,
        is_new=True,
        similarity=best[1] if best else 0.0,
    )
