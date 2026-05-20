from __future__ import annotations

from dataclasses import dataclass

import psutil

from app.domain.models import DiarizationMode
from app.settings import get_settings


@dataclass(frozen=True)
class ResourceDecision:
    stt_model: str
    diarization_mode: DiarizationMode
    available_memory_gb: float
    reason: str


def decide(available_memory_gb: float | None = None) -> ResourceDecision:
    """Pick STT model + diarization mode based on current free memory.

    Tiers (clean Mac mini assumption):
      >= 8 GB: large-v3-q5_0 + registry+finalize
      5~8 GB: small-q5_0 + registry+finalize (if mem allows)
      3~5 GB: base-q5_0 + registry only
      < 3 GB: base-q5_0 + diarization disabled
    """
    settings = get_settings()
    if available_memory_gb is None:
        available_memory_gb = psutil.virtual_memory().available / (1024**3)

    if settings.force_stt_model and settings.force_diarization_mode:
        return ResourceDecision(
            stt_model=settings.force_stt_model,
            diarization_mode=DiarizationMode(settings.force_diarization_mode),
            available_memory_gb=available_memory_gb,
            reason="forced by settings",
        )

    if available_memory_gb >= 8:
        return ResourceDecision(
            stt_model=settings.force_stt_model or "large-v3-q5_0",
            diarization_mode=DiarizationMode(
                settings.force_diarization_mode or "registry+finalize"
            ),
            available_memory_gb=available_memory_gb,
            reason=">=8GB tier",
        )
    if available_memory_gb >= 5:
        return ResourceDecision(
            stt_model=settings.force_stt_model or "small-q5_0",
            diarization_mode=DiarizationMode(
                settings.force_diarization_mode or "registry+finalize"
            ),
            available_memory_gb=available_memory_gb,
            reason="5-8GB tier",
        )
    if available_memory_gb >= 3:
        return ResourceDecision(
            stt_model=settings.force_stt_model or "base-q5_0",
            diarization_mode=DiarizationMode(settings.force_diarization_mode or "registry"),
            available_memory_gb=available_memory_gb,
            reason="3-5GB tier (finalize skipped)",
        )
    return ResourceDecision(
        stt_model=settings.force_stt_model or "base-q5_0",
        diarization_mode=DiarizationMode(settings.force_diarization_mode or "disabled"),
        available_memory_gb=available_memory_gb,
        reason="<3GB tier (diarization disabled)",
    )
