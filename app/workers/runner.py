from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.diarization.pyannote_full import (
    FinalizeDiarizer,
    PyannoteFinalizeDiarizer,
)
from app.domain.resource_policy import decide
from app.settings import get_settings
from app.storage.db import session_scope
from app.storage.orm import Chunk, Job, Recording, Segment
from app.stt.whisper_cpp import WhisperCppNotConfiguredError
from app.workers.events import get_event_bus
from app.workers.factory import get_embedding_engine, get_live_diarizer, get_stt_engine
from app.workers.processor import ProcessingDeps, chunk_result_payload, process_chunk
from app.workers.queue import claim_next_job, complete_job, fail_job

log = logging.getLogger(__name__)

_pyannote_pipeline: FinalizeDiarizer | None = None


def get_finalize_diarizer() -> FinalizeDiarizer | None:
    """Return a cached pyannote pipeline if HF_TOKEN configured, else None."""
    global _pyannote_pipeline
    if _pyannote_pipeline is not None:
        return _pyannote_pipeline
    settings = get_settings()
    if not settings.hf_token:
        return None
    try:
        _pyannote_pipeline = PyannoteFinalizeDiarizer(hf_token=settings.hf_token)
        return _pyannote_pipeline
    except Exception as e:
        log.exception("failed to load pyannote pipeline: %s", e)
        return None


def reset_finalize_diarizer() -> None:
    global _pyannote_pipeline
    _pyannote_pipeline = None


def set_finalize_diarizer(diarizer: FinalizeDiarizer | None) -> None:
    """For tests: inject a mock diarizer."""
    global _pyannote_pipeline
    _pyannote_pipeline = diarizer


def run_once(worker_id: str | None = None) -> bool:
    worker_id = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
    with session_scope() as session:
        job = claim_next_job(session, worker_id)
        if job is None:
            return False
        job_id = job.id

    with session_scope() as session:
        job = session.get(Job, job_id)
        assert job is not None
        try:
            if job.kind == "chunk_stt":
                _handle_chunk_job(session, job)
            elif job.kind == "finalize_pyannote":
                _handle_finalize_job(session, job)
            else:
                raise RuntimeError(f"unknown job kind: {job.kind}")
            complete_job(session, job)
            return True
        except Exception as exc:
            log.exception("job %s failed", job.id)
            fail_job(session, job, error=f"{type(exc).__name__}: {exc}")
            error_code = _worker_error_code(exc)
            if job.kind == "chunk_stt" and job.chunk_index is not None:
                chunk = session.scalar(
                    select(Chunk).where(
                        Chunk.recording_id == job.recording_id,
                        Chunk.chunk_index == job.chunk_index,
                    )
                )
                if chunk is not None:
                    chunk.status = "failed"
                    chunk.error_message = str(exc)
            payload: dict[str, Any] = {
                "recording_id": job.recording_id,
                "chunk_index": job.chunk_index,
                "error": {
                    "error_code": error_code,
                    "message": str(exc),
                    "details": {},
                },
            }
            get_event_bus().publish_sync(job.recording_id, "chunk_failed", payload, user_id=job.user_id)
            return True


def _worker_error_code(exc: Exception) -> str:
    if isinstance(exc, WhisperCppNotConfiguredError) and "model file not found" in str(exc):
        return "STT_MODEL_NOT_FOUND"
    if isinstance(exc, WhisperCppNotConfiguredError):
        return "STT_ENGINE_NOT_CONFIGURED"
    return "WORKER_FAILURE"


def _handle_chunk_job(session: Session, job: Job) -> None:
    chunk = session.scalar(
        select(Chunk).where(
            Chunk.recording_id == job.recording_id,
            Chunk.chunk_index == job.chunk_index,
        )
    )
    if chunk is None:
        raise RuntimeError(
            f"chunk not found for recording_id={job.recording_id} index={job.chunk_index}"
        )
    chunk.status = "processing"
    session.flush()

    decision = decide()
    deps = ProcessingDeps(
        stt_engine=get_stt_engine(),
        embedding_engine=get_embedding_engine(),
        resource_decision=decision,
        live_diarizer=get_live_diarizer(),
    )
    process_chunk(session, chunk=chunk, deps=deps)

    payload = chunk_result_payload(
        session,
        chunk=chunk,
        diarization_mode=decision.diarization_mode,
        stt_model=decision.stt_model,
    )
    get_event_bus().publish_sync(job.recording_id, "chunk_completed", payload, user_id=job.user_id)


def _handle_finalize_job(session: Session, job: Job) -> None:
    rec = session.get(Recording, job.recording_id)
    if rec is None:
        raise RuntimeError(f"recording not found: {job.recording_id}")

    get_event_bus().publish_sync(
        job.recording_id,
        "finalize_started",
        {"recording_id": job.recording_id},
        user_id=job.user_id,
    )

    # Finalize is now metadata-only. Live chunk processing is the source of truth
    # for speaker assignment; running full-file pyannote here can be very slow for
    # long recordings and would rewrite already-streamed speaker IDs.
    diarized = False
    skip_reason: str | None = "finalize diarization disabled; live chunk diarization is authoritative"
    label_mapping: dict[str, str] = {}

    rec.status = "completed"
    rec.finalized_at = datetime.now(UTC)
    if diarized:
        rec.diarization_finalized_at = datetime.now(UTC)

    total_segments = session.scalar(
        select(func.count()).select_from(Segment).where(Segment.recording_id == job.recording_id)
    )
    payload = {
        "recording_id": job.recording_id,
        "diarization_finalized": diarized,
        "skip_reason": skip_reason,
        "label_mapping": label_mapping,
        "missing_chunks": _missing_chunk_indexes(session, job.recording_id),
        "total_segments": int(total_segments or 0),
    }
    get_event_bus().publish_sync(job.recording_id, "finalize_completed", payload, user_id=job.user_id)


def _missing_chunk_indexes(session: Session, recording_id: str) -> list[int]:
    rows = session.scalars(
        select(Chunk.chunk_index)
        .where(Chunk.recording_id == recording_id)
        .order_by(Chunk.chunk_index)
    ).all()
    if not rows:
        return []
    expected = set(range(0, max(rows) + 1))
    got = set(rows)
    return sorted(expected - got)


def run_forever(stop_after: int | None = None) -> None:
    settings = get_settings()
    processed = 0
    while True:
        did_work = run_once()
        if did_work:
            processed += 1
            if stop_after is not None and processed >= stop_after:
                return
        else:
            time.sleep(settings.worker_poll_interval_sec)
