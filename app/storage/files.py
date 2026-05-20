from __future__ import annotations

import re
from pathlib import Path

from app.api.errors import ApiError
from app.settings import get_settings

_RECORDING_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,63}$")


def validate_recording_id(recording_id: str) -> None:
    if not _RECORDING_ID_RE.match(recording_id):
        raise ApiError(
            status_code=422,
            error_code="INVALID_RECORDING_ID",
            message="recording_id must match ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$",
            details={"recording_id": recording_id},
        )


def chunks_raw_dir(recording_id: str) -> Path:
    validate_recording_id(recording_id)
    p = get_settings().chunks_dir(recording_id) / "raw"
    p.mkdir(parents=True, exist_ok=True)
    return p


def chunks_wav_dir(recording_id: str) -> Path:
    validate_recording_id(recording_id)
    p = get_settings().chunks_dir(recording_id) / "wav"
    p.mkdir(parents=True, exist_ok=True)
    return p


def raw_chunk_path(recording_id: str, chunk_index: int, suffix: str) -> Path:
    suffix = suffix.lstrip(".")
    if not re.fullmatch(r"[A-Za-z0-9]{1,8}", suffix):
        raise ApiError(
            status_code=415,
            error_code="UNSUPPORTED_AUDIO_FORMAT",
            message="unsupported audio extension",
            details={"suffix": suffix},
        )
    return chunks_raw_dir(recording_id) / f"chunk-{chunk_index:06d}.{suffix}"


def wav_chunk_path(recording_id: str, chunk_index: int) -> Path:
    return chunks_wav_dir(recording_id) / f"chunk-{chunk_index:06d}.wav"


def write_chunk_bytes(path: Path, data: bytes, *, max_bytes: int | None = None) -> None:
    limit = max_bytes if max_bytes is not None else get_settings().max_chunk_bytes
    if len(data) > limit:
        raise ApiError(
            status_code=413,
            error_code="PAYLOAD_TOO_LARGE",
            message=f"chunk exceeds {limit} bytes",
            details={"size": len(data), "limit": limit},
        )
    path.write_bytes(data)
