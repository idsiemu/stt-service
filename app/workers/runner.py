from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.diarization.finalize import run_finalize_diarization
from app.diarization.pyannote_full import (
    FinalizeDiarizer,
    PyannoteFinalizeDiarizer,
)
from app.domain.resource_policy import decide
from app.settings import get_settings
from app.storage.db import session_scope
from app.storage.orm import Chunk, Job, Recording, Segment
from app.workers.events import get_event_bus
from app.workers.factory import get_embedding_engine, get_stt_engine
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
            payload: dict[str, Any] = {
                "recording_id": job.recording_id,
                "chunk_index": job.chunk_index,
                "error": {
                    "error_code": "WORKER_FAILURE",
                    "message": str(exc),
                    "details": {},
                },
            }
            get_event_bus().publish_sync(job.recording_id, "chunk_failed", payload, user_id=job.user_id)
            return True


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

    diarized = False
    skip_reason: str | None = None
    label_mapping: dict[str, str] = {}

    diarizer = get_finalize_diarizer()
    if diarizer is None:
        skip_reason = "pyannote not configured (HF_TOKEN missing or load failed)"
    else:
        try:
            success, mapping, reason = run_finalize_diarization(
                session, recording_id=job.recording_id, diarizer=diarizer
            )
            diarized = success
            label_mapping = mapping
            if not success:
                skip_reason = reason
        except Exception as exc:
            log.exception("finalize diarization failed for %s", job.recording_id)
            skip_reason = f"{type(exc).__name__}: {exc}"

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
