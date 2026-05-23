from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.settings import get_settings
from app.storage.orm import Job


def enqueue_chunk_stt(
    session: Session,
    *,
    recording_id: str,
    chunk_index: int,
    user_id: str | None = None,
) -> Job:
    job = Job(
        user_id=user_id,
        recording_id=recording_id,
        chunk_index=chunk_index,
        kind="chunk_stt",
        status="pending",
    )
    session.add(job)
    session.flush()
    return job


def enqueue_finalize(session: Session, *, recording_id: str, user_id: str | None = None) -> Job:
    job = Job(
        user_id=user_id,
        recording_id=recording_id,
        chunk_index=None,
        kind="finalize_pyannote",
        status="pending",
    )
    session.add(job)
    session.flush()
    return job


def claim_next_job(session: Session, worker_id: str) -> Job | None:
    """Claim the next pending job using SELECT ... FOR UPDATE SKIP LOCKED.

    For SQLite (test fallback) this degrades to a non-locking SELECT but still
    works because tests typically use a single worker.
    """
    dialect = session.bind.dialect.name if session.bind is not None else ""
    stmt = (
        select(Job)
        .where(Job.status == "pending")
        .order_by(Job.created_at.asc(), Job.id.asc())
        .limit(1)
    )
    if dialect in ("mysql", "mariadb", "postgresql"):
        stmt = stmt.with_for_update(skip_locked=True)
    job = session.scalars(stmt).first()
    if job is None:
        return None
    settings = get_settings()
    if job.attempts >= settings.job_max_attempts:
        job.status = "failed"
        session.flush()
        return None
    job.status = "processing"
    job.attempts += 1
    job.claimed_by = worker_id
    job.claimed_at = datetime.now(UTC)
    session.flush()
    return job


def complete_job(session: Session, job: Job) -> None:
    job.status = "completed"
    session.flush()


def fail_job(session: Session, job: Job, error: str) -> None:
    job.status = "failed" if job.attempts >= get_settings().job_max_attempts else "pending"
    job.last_error = error
    session.flush()
