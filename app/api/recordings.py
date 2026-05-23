from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Header, Path, Query, Request, UploadFile, status
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.auth import CurrentUser
from app.api.errors import ApiError
from app.domain.resource_policy import decide
from app.domain.transcript_merge import to_markdown, to_text
from app.storage.db import session_scope
from app.storage.files import raw_chunk_path, validate_recording_id, write_chunk_bytes
from app.storage.orm import Chunk, LlmConnection, MeetingSummary, Recording, Segment, VoiceProfile
from app.workers.events import get_event_bus
from app.workers.processor import chunk_result_payload
from app.workers.queue import enqueue_chunk_stt, enqueue_finalize

router = APIRouter(prefix="/recordings", tags=["recordings"])


class SummaryRequest(BaseModel):
    llm_connection_id: str = Field(alias="llmConnectionId")
    summary_type: str = Field(default="meeting_minutes", alias="summaryType")


@router.post("", status_code=status.HTTP_201_CREATED)
def create_recording(request: Request, current_user: CurrentUser) -> dict[str, Any]:
    request_id = getattr(request.state, "request_id", str(uuid.uuid4()))
    with session_scope() as session:
        for _ in range(5):
            recording_id = f"rec-{uuid.uuid4().hex}"
            if session.get(Recording, recording_id) is None:
                rec = Recording(
                    recording_id=recording_id,
                    user_id=current_user.id,
                    status="created",
                )
                session.add(rec)
                session.flush()
                return {
                    "recording_id": recording_id,
                    "status": rec.status,
                    "request_id": request_id,
                }
    raise ApiError(
        status_code=500,
        error_code="RECORDING_ID_GENERATION_FAILED",
        message="could not generate a unique recording_id",
        details={},
    )


@router.post("/{recording_id}/chunks", status_code=status.HTTP_202_ACCEPTED)
async def upload_chunk(
    recording_id: Annotated[str, Path(min_length=1, max_length=64)],
    request: Request,
    current_user: CurrentUser,
    chunk_index: Annotated[int, Form()],
    audio: Annotated[UploadFile, File()],
    duration_sec: Annotated[float, Form()] = 10.0,
    overlap_sec: Annotated[float, Form()] = 2.0,
    is_final: Annotated[bool, Form()] = False,
    started_at: Annotated[str | None, Form()] = None,
    client_chunk_id: Annotated[str | None, Form()] = None,
) -> JSONResponse:
    validate_recording_id(recording_id)
    if chunk_index < 0:
        raise ApiError(
            status_code=422,
            error_code="INVALID_CHUNK_INDEX",
            message="chunk_index must be >= 0",
            details={"chunk_index": chunk_index},
        )
    if duration_sec <= 0 or duration_sec > 60:
        raise ApiError(
            status_code=422,
            error_code="INVALID_DURATION",
            message="duration_sec must be in (0, 60]",
            details={"duration_sec": duration_sec},
        )
    if overlap_sec < 0 or overlap_sec >= duration_sec:
        raise ApiError(
            status_code=422,
            error_code="INVALID_OVERLAP",
            message="overlap_sec must be in [0, duration_sec)",
            details={"overlap_sec": overlap_sec, "duration_sec": duration_sec},
        )
    if chunk_index == 0 and overlap_sec != 0:
        # Force first chunk overlap to 0 (clients may send 2 inadvertently)
        overlap_sec = 0.0

    suffix = (audio.filename or "audio.wav").rsplit(".", 1)[-1].lower() or "wav"
    payload = await audio.read()
    if not payload:
        raise ApiError(
            status_code=422,
            error_code="MISSING_AUDIO",
            message="audio file is empty",
            details={},
        )

    raw_path = raw_chunk_path(recording_id, chunk_index, suffix)
    write_chunk_bytes(raw_path, payload)

    started_dt = _parse_started_at(started_at)
    request_id = getattr(request.state, "request_id", str(uuid.uuid4()))

    with session_scope() as session:
        rec = session.get(Recording, recording_id)
        if rec is None:
            rec = Recording(recording_id=recording_id, user_id=current_user.id, status="receiving")
            session.add(rec)
            session.flush()
        elif rec.user_id != current_user.id:
            raise ApiError(
                status_code=404,
                error_code="RECORDING_NOT_FOUND",
                message="recording does not exist",
                details={"recording_id": recording_id},
            )
        elif rec.status == "created":
            rec.status = "receiving"

        existing = session.scalar(
            select(Chunk).where(
                Chunk.recording_id == recording_id,
                Chunk.user_id == current_user.id,
                Chunk.chunk_index == chunk_index,
            )
        )
        if existing is not None:
            if client_chunk_id and existing.client_chunk_id == client_chunk_id:
                return JSONResponse(
                    status_code=202,
                    content={
                        "recording_id": recording_id,
                        "chunk_index": chunk_index,
                        "status": existing.status,
                        "request_id": request_id,
                    },
                )
            raise ApiError(
                status_code=409,
                error_code="DUPLICATE_CHUNK",
                message="chunk already exists",
                details={"recording_id": recording_id, "chunk_index": chunk_index},
            )

        chunk = Chunk(
            recording_id=recording_id,
            user_id=current_user.id,
            chunk_index=chunk_index,
            duration_sec=duration_sec,
            overlap_sec=overlap_sec,
            is_final=is_final,
            started_at=started_dt,
            raw_path=str(raw_path),
            status="queued",
            client_chunk_id=client_chunk_id,
        )
        session.add(chunk)
        session.flush()
        enqueue_chunk_stt(session, recording_id=recording_id, chunk_index=chunk_index, user_id=current_user.id)

    return JSONResponse(
        status_code=202,
        content={
            "recording_id": recording_id,
            "chunk_index": chunk_index,
            "status": "queued",
            "request_id": request_id,
        },
    )


@router.post("/{recording_id}/summary", status_code=status.HTTP_201_CREATED)
def create_summary(recording_id: str, payload: SummaryRequest, current_user: CurrentUser) -> dict[str, Any]:
    validate_recording_id(recording_id)
    with session_scope() as session:
        rec = session.get(Recording, recording_id)
        if rec is None or rec.user_id != current_user.id:
            raise ApiError(
                status_code=404,
                error_code="RECORDING_NOT_FOUND",
                message="recording does not exist",
                details={"recording_id": recording_id},
            )
        conn = session.scalar(
            select(LlmConnection).where(
                LlmConnection.id == payload.llm_connection_id,
                LlmConnection.user_id == current_user.id,
                LlmConnection.revoked_at.is_(None),
                LlmConnection.status == "connected",
            )
        )
        if conn is None:
            raise ApiError(
                status_code=404,
                error_code="LLM_CONNECTION_NOT_FOUND",
                message="LLM connection does not exist",
                details={"connection_id": payload.llm_connection_id},
            )
        segs = session.scalars(
            select(Segment)
            .where(Segment.recording_id == recording_id, Segment.user_id == current_user.id)
            .order_by(Segment.start_sec, Segment.chunk_index)
        ).all()
        if not segs:
            raise ApiError(
                status_code=409,
                error_code="TRANSCRIPT_NOT_READY",
                message="transcript is not ready",
                details={"recording_id": recording_id},
            )
        transcript = "\n".join(f"[{s.speaker or 'speaker'}] {s.text}" for s in segs)
        markdown = _build_local_summary_markdown(
            transcript=transcript,
            provider=conn.provider,
            model=conn.model,
            summary_type=payload.summary_type,
        )
        summary = MeetingSummary(
            id=f"sum_{uuid.uuid4().hex[:20]}",
            user_id=current_user.id,
            recording_id=recording_id,
            llm_connection_id=conn.id,
            provider=conn.provider,
            model=conn.model,
            summary_type=payload.summary_type,
            markdown=markdown,
        )
        session.add(summary)
        session.flush()
        return {
            "recordingId": recording_id,
            "summaryId": summary.id,
            "llmConnectionId": conn.id,
            "provider": conn.provider,
            "model": conn.model,
            "markdown": markdown,
        }


@router.get("/{recording_id}/summary")
def list_summaries(recording_id: str, current_user: CurrentUser) -> dict[str, Any]:
    validate_recording_id(recording_id)
    with session_scope() as session:
        rec = session.get(Recording, recording_id)
        if rec is None or rec.user_id != current_user.id:
            raise ApiError(
                status_code=404,
                error_code="RECORDING_NOT_FOUND",
                message="recording does not exist",
                details={"recording_id": recording_id},
            )
        rows = session.scalars(
            select(MeetingSummary)
            .where(MeetingSummary.recording_id == recording_id, MeetingSummary.user_id == current_user.id)
            .order_by(MeetingSummary.created_at.desc())
        ).all()
        return {
            "recordingId": recording_id,
            "summaries": [
                {
                    "summaryId": s.id,
                    "llmConnectionId": s.llm_connection_id,
                    "provider": s.provider,
                    "model": s.model,
                    "summaryType": s.summary_type,
                    "markdown": s.markdown,
                    "createdAt": s.created_at.isoformat() if s.created_at else None,
                }
                for s in rows
            ],
        }


@router.get("/{recording_id}")
def get_recording(recording_id: str, current_user: CurrentUser) -> dict[str, Any]:
    validate_recording_id(recording_id)
    decision = decide()
    with session_scope() as session:
        rec = session.get(Recording, recording_id)
        if rec is None or rec.user_id != current_user.id:
            raise ApiError(
                status_code=404,
                error_code="RECORDING_NOT_FOUND",
                message="recording does not exist",
                details={"recording_id": recording_id},
            )

        chunks = session.scalars(
            select(Chunk).where(Chunk.recording_id == recording_id, Chunk.user_id == current_user.id)
        ).all()
        completed = sum(1 for c in chunks if c.status == "completed")
        failed = sum(1 for c in chunks if c.status == "failed")

        speakers = _summarize_speakers(session, recording_id)

        return {
            "recording_id": rec.recording_id,
            "status": rec.status,
            "created_at": rec.created_at.isoformat() if rec.created_at else None,
            "finalized_at": rec.finalized_at.isoformat() if rec.finalized_at else None,
            "diarization_finalized_at": (
                rec.diarization_finalized_at.isoformat()
                if rec.diarization_finalized_at
                else None
            ),
            "total_chunks_received": len(chunks),
            "chunks_completed": completed,
            "chunks_failed": failed,
            "speakers": speakers,
            "stt_model": decision.stt_model,
            "diarization_mode": decision.diarization_mode.value,
        }


@router.get("/{recording_id}/chunks/{chunk_index}")
def get_chunk(recording_id: str, chunk_index: int, current_user: CurrentUser) -> dict[str, Any]:
    validate_recording_id(recording_id)
    decision = decide()
    with session_scope() as session:
        chunk = session.scalar(
            select(Chunk).where(
                Chunk.recording_id == recording_id,
                Chunk.user_id == current_user.id,
                Chunk.chunk_index == chunk_index,
            )
        )
        if chunk is None:
            raise ApiError(
                status_code=404,
                error_code="CHUNK_NOT_FOUND",
                message="chunk does not exist",
                details={"recording_id": recording_id, "chunk_index": chunk_index},
            )
        return chunk_result_payload(
            session,
            chunk=chunk,
            diarization_mode=decision.diarization_mode,
            stt_model=decision.stt_model,
        )


@router.get("/{recording_id}/transcript")
def get_transcript(
    recording_id: str,
    current_user: CurrentUser,
    format: Annotated[str, Query(pattern="^(json|text|markdown)$")] = "json",
):
    validate_recording_id(recording_id)
    with session_scope() as session:
        rec = session.get(Recording, recording_id)
        if rec is None or rec.user_id != current_user.id:
            raise ApiError(
                status_code=404,
                error_code="RECORDING_NOT_FOUND",
                message="recording does not exist",
                details={"recording_id": recording_id},
            )
        segs = session.scalars(
            select(Segment)
            .where(Segment.recording_id == recording_id)
            .where(Segment.user_id == current_user.id)
            .order_by(Segment.start_sec, Segment.chunk_index)
        ).all()

        from app.domain.models import TranscriptSegment

        models = [
            TranscriptSegment(
                id=s.id,
                chunk_index=s.chunk_index,
                start_sec=s.start_sec,
                end_sec=s.end_sec,
                text=s.text,
                speaker=s.speaker,
                confidence=s.confidence,
                is_overlap=s.is_overlap,
            )
            for s in segs
        ]
        if format == "json":
            return {"recording_id": recording_id, "segments": [m.model_dump() for m in models]}
        if format == "markdown":
            return PlainTextResponse(to_markdown(models, recording_id), media_type="text/markdown; charset=utf-8")
        return PlainTextResponse(to_text(models), media_type="text/plain; charset=utf-8")


@router.post("/{recording_id}/finalize")
def finalize_recording(recording_id: str, request: Request, current_user: CurrentUser) -> dict[str, Any]:
    validate_recording_id(recording_id)
    request_id = getattr(request.state, "request_id", str(uuid.uuid4()))
    with session_scope() as session:
        rec = session.get(Recording, recording_id)
        if rec is None or rec.user_id != current_user.id:
            raise ApiError(
                status_code=404,
                error_code="RECORDING_NOT_FOUND",
                message="recording does not exist",
                details={"recording_id": recording_id},
            )
        missing = _missing_chunks(session, recording_id)
        enqueue_finalize(session, recording_id=recording_id, user_id=current_user.id)
        rec.status = "processing"
    return {
        "recording_id": recording_id,
        "status": "finalize_queued",
        "missing_chunks": missing,
        "request_id": request_id,
    }


@router.get("/{recording_id}/events")
async def events(
    recording_id: str,
    current_user: CurrentUser,
    last_event_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None,
):
    validate_recording_id(recording_id)
    with session_scope() as session:
        rec = session.get(Recording, recording_id)
        if rec is None or rec.user_id != current_user.id:
            raise ApiError(
                status_code=404,
                error_code="RECORDING_NOT_FOUND",
                message="recording does not exist",
                details={"recording_id": recording_id},
            )
    after: int | None = None
    if last_event_id is not None:
        try:
            after = int(last_event_id)
        except ValueError:
            after = None
    bus = get_event_bus()

    async def gen():
        async for ev in bus.subscribe(recording_id, last_event_id=after):
            yield ev.to_sse()

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


# --- helpers ---

def _build_local_summary_markdown(*, transcript: str, provider: str, model: str, summary_type: str) -> str:
    """MVP summary renderer.

    This deliberately does not call Hermes. The provider/model/credential row is
    validated and recorded here; a real provider adapter can replace this body
    when the official Codex/OpenAI call path is enabled.
    """
    return (
        f"# Meeting Summary\n\n"
        f"- Provider: `{provider}`\n"
        f"- Model: `{model}`\n"
        f"- Summary type: `{summary_type}`\n\n"
        f"## Transcript Basis\n\n{transcript}\n"
    )


def _parse_started_at(value: str | None) -> datetime:
    if not value:
        return datetime.now(UTC)
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise ApiError(
            status_code=422,
            error_code="INVALID_STARTED_AT",
            message="started_at must be ISO 8601",
            details={"started_at": value},
        ) from e
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _missing_chunks(session: Session, recording_id: str) -> list[int]:
    indexes = session.scalars(
        select(Chunk.chunk_index).where(Chunk.recording_id == recording_id).order_by(Chunk.chunk_index)
    ).all()
    if not indexes:
        return []
    expected = set(range(0, max(indexes) + 1))
    return sorted(expected - set(indexes))


def _summarize_speakers(session: Session, recording_id: str) -> list[dict[str, Any]]:
    profiles = session.scalars(
        select(VoiceProfile).where(VoiceProfile.recording_id == recording_id)
    ).all()
    out: list[dict[str, Any]] = []
    for p in profiles:
        first = session.scalar(
            select(Segment.start_sec)
            .where(Segment.recording_id == recording_id, Segment.speaker == p.speaker_id)
            .order_by(Segment.start_sec.asc())
            .limit(1)
        )
        count = session.scalar(
            select(func.count())
            .select_from(Segment)
            .where(Segment.recording_id == recording_id, Segment.speaker == p.speaker_id)
        )
        out.append(
            {
                "speaker_id": p.speaker_id,
                "first_seen_sec": float(first) if first is not None else 0.0,
                "segment_count": int(count or 0),
            }
        )
    return out
