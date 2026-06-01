from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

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
      >= 8 GB: large-v3-q5_0 + live registry
      5~8 GB: small-q5_0 + live registry
      3~5 GB: base-q5_0 + live registry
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
        return _available_decision(
            preferred_model=settings.force_stt_model or "large-v3-q5_0",
            fallback_model=settings.whisper_default_model,
            diarization_mode=DiarizationMode(
                settings.force_diarization_mode or "registry"
            ),
            available_memory_gb=available_memory_gb,
            reason=">=8GB tier",
            model_dir=settings.whisper_model_dir,
        )
    if available_memory_gb >= 5:
        return _available_decision(
            preferred_model=settings.force_stt_model or "small-q5_0",
            fallback_model=settings.whisper_default_model,
            diarization_mode=DiarizationMode(
                settings.force_diarization_mode or "registry"
            ),
            available_memory_gb=available_memory_gb,
            reason="5-8GB tier",
            model_dir=settings.whisper_model_dir,
        )
    if available_memory_gb >= 3:
        return _available_decision(
            preferred_model=settings.force_stt_model or "base-q5_0",
            fallback_model=settings.whisper_default_model,
            diarization_mode=DiarizationMode(settings.force_diarization_mode or "registry"),
            available_memory_gb=available_memory_gb,
            reason="3-5GB tier (finalize skipped)",
            model_dir=settings.whisper_model_dir,
        )
    return _available_decision(
        preferred_model=settings.force_stt_model or "base-q5_0",
        fallback_model=settings.whisper_default_model,
        diarization_mode=DiarizationMode(settings.force_diarization_mode or "disabled"),
        available_memory_gb=available_memory_gb,
        reason="<3GB tier (diarization disabled)",
        model_dir=settings.whisper_model_dir,
    )


def _available_decision(
    *,
    preferred_model: str,
    fallback_model: str,
    diarization_mode: DiarizationMode,
    available_memory_gb: float,
    reason: str,
    model_dir: str,
) -> ResourceDecision:
    selected_model = _select_existing_model(
        preferred_model=preferred_model,
        fallback_model=fallback_model,
        model_dir=model_dir,
    )
    selected_reason = reason
    if selected_model != preferred_model:
        selected_reason = f"{reason}; fallback to installed model {selected_model}"
    return ResourceDecision(
        stt_model=selected_model,
        diarization_mode=diarization_mode,
        available_memory_gb=available_memory_gb,
        reason=selected_reason,
    )


def _select_existing_model(*, preferred_model: str, fallback_model: str, model_dir: str) -> str:
    if not model_dir:
        return preferred_model
    directory = Path(model_dir)
    if not directory.exists():
        return preferred_model
    preferred_path = directory / f"ggml-{preferred_model}.bin"
    if preferred_path.exists():
        return preferred_model
    fallback_path = directory / f"ggml-{fallback_model}.bin"
    if fallback_path.exists():
        return fallback_model
    return preferred_model
