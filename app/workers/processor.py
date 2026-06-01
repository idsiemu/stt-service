from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.audio.normalize import normalize_to_wav
from app.diarization.base import EmbeddingEngine
from app.diarization.live import LiveDiarizationTurn, LiveDiarizer
from app.diarization.registry import match_or_register
from app.domain.models import DiarizationMode
from app.domain.resource_policy import ResourceDecision
from app.settings import get_settings
from app.storage.files import wav_chunk_path
from app.storage.orm import Chunk, Recording, Segment
from app.stt.base import SttEngine


@dataclass
class ProcessingDeps:
    stt_engine: SttEngine
    embedding_engine: EmbeddingEngine
    resource_decision: ResourceDecision
    live_diarizer: LiveDiarizer | None = None


def process_chunk(
    session: Session,
    *,
    chunk: Chunk,
    deps: ProcessingDeps,
) -> list[Segment]:
    """Pipeline for a single chunk: normalize → STT → embeddings → registry → dedup → save."""
    settings = get_settings()
    recording_id = chunk.recording_id
    chunk_index = chunk.chunk_index

    # 1. ffmpeg normalize
    wav_path = wav_chunk_path(recording_id, chunk_index)
    normalize_to_wav(Path(chunk.raw_path), wav_path)
    chunk.wav_path = str(wav_path)

    # 2. STT
    stt_segments = deps.stt_engine.transcribe(
        wav_path,
        model=deps.resource_decision.stt_model,
        language=settings.whisper_lang,
        timeout_sec=settings.stt_timeout_sec,
    )

    # 3. Compute absolute time offset for this chunk
    # absolute_start = chunk.started_at + relative_start_sec
    # But started_at is the recording-relative wall clock. We treat segments as
    # offsets from the start of the chunk's audio window, in seconds.
    # The chunk's audio window covers [chunk_offset_sec, chunk_offset_sec + duration_sec]
    # where chunk_offset_sec = (chunk.started_at - first_chunk.started_at).total_seconds()
    chunk_offset_sec = _chunk_offset_sec(session, chunk)

    # 4. Run live diarization once for this chunk. Its local SPEAKER_XX labels are
    # not persisted; we persist/match the returned voice vectors against the
    # recording-level registry so speaker IDs remain stable across chunks.
    diarization_mode = deps.resource_decision.diarization_mode
    live_turns: list[LiveDiarizationTurn] = []
    if diarization_mode != DiarizationMode.DISABLED and deps.live_diarizer is not None:
        live_turns = deps.live_diarizer.diarize(wav_path)

    # 5. For each STT segment: prefer overlapping live diarization vector, then
    # fall back to the legacy segment embedder if live diarization is unavailable.
    persisted: list[Segment] = []
    for s in stt_segments:
        speaker = None
        confidence = s.confidence
        if diarization_mode != DiarizationMode.DISABLED:
            live_turn = _best_overlapping_turn(live_turns, s.start_sec, s.end_sec)
            if live_turn is not None:
                if live_turn.low_confidence:
                    speaker = "uncertain"
                else:
                    match = match_or_register(
                        session,
                        recording_id=recording_id,
                        user_id=chunk.user_id,
                        embedding=live_turn.embedding,
                    )
                    speaker = match.speaker_id
            else:
                emb = deps.embedding_engine.extract(
                    wav_path, start_sec=s.start_sec, end_sec=s.end_sec
                )
                if emb.low_confidence:
                    speaker = "uncertain"
                else:
                    match = match_or_register(
                        session,
                        recording_id=recording_id,
                        user_id=chunk.user_id,
                        embedding=emb.vector,
                    )
                    speaker = match.speaker_id

        abs_start = chunk_offset_sec + s.start_sec
        abs_end = chunk_offset_sec + s.end_sec
        is_overlap = s.start_sec < chunk.overlap_sec

        seg = Segment(
            recording_id=recording_id,
            user_id=chunk.user_id,
            chunk_index=chunk_index,
            start_sec=abs_start,
            end_sec=abs_end,
            text=s.text,
            speaker=speaker,
            confidence=confidence,
            is_overlap=is_overlap,
        )
        persisted.append(seg)

    # 5. Overlap dedup: replace prior chunk's tail segments with this chunk's overlap segments
    if chunk_index > 0 and chunk.overlap_sec > 0:
        overlap_boundary = chunk_offset_sec + chunk.overlap_sec
        session.execute(
            delete(Segment).where(
                Segment.recording_id == recording_id,
                Segment.chunk_index == chunk_index - 1,
                Segment.start_sec >= chunk_offset_sec,
                Segment.start_sec < overlap_boundary,
            )
        )

    # 6. Persist new segments
    for seg in persisted:
        session.add(seg)
    session.flush()

    # 7. Mark chunk completed
    chunk.status = "completed"
    chunk.processed_at = datetime.now(UTC)

    # 8. Update recording status
    rec = session.get(Recording, recording_id)
    if rec is not None and rec.status in ("created", "receiving"):
        rec.status = "receiving"

    return persisted


def _best_overlapping_turn(
    turns: list[LiveDiarizationTurn], start_sec: float, end_sec: float
) -> LiveDiarizationTurn | None:
    best: LiveDiarizationTurn | None = None
    best_overlap = 0.0
    for turn in turns:
        overlap = max(0.0, min(end_sec, turn.end_sec) - max(start_sec, turn.start_sec))
        if overlap > best_overlap:
            best = turn
            best_overlap = overlap
    return best


def _chunk_offset_sec(session: Session, chunk: Chunk) -> float:
    """Compute chunk_offset_sec relative to the first chunk in this recording.

    For chunk_index N with duration=10s and overlap=2s:
      offset = (10 - 2) * N = 8 * N
    More generally we use started_at if first chunk is known; fallback to formula.
    """
    if chunk.chunk_index == 0:
        return 0.0
    first = session.scalar(
        select(Chunk).where(
            Chunk.recording_id == chunk.recording_id,
            Chunk.chunk_index == 0,
        )
    )
    if first is not None and first.started_at is not None and chunk.started_at is not None:
        delta = (chunk.started_at - first.started_at).total_seconds()
        if delta >= 0:
            return float(delta)
    stride = chunk.duration_sec - chunk.overlap_sec
    return float(chunk.chunk_index * stride)


def chunk_result_payload(
    session: Session,
    *,
    chunk: Chunk,
    diarization_mode: DiarizationMode,
    stt_model: str,
) -> dict[str, Any]:
    segs = session.scalars(
        select(Segment)
        .where(Segment.recording_id == chunk.recording_id, Segment.chunk_index == chunk.chunk_index)
        .order_by(Segment.start_sec)
    ).all()
    return {
        "recording_id": chunk.recording_id,
        "chunk_index": chunk.chunk_index,
        "status": chunk.status,
        "received_at": chunk.received_at.isoformat() if chunk.received_at else None,
        "processed_at": chunk.processed_at.isoformat() if chunk.processed_at else None,
        "started_at": chunk.started_at.isoformat() if chunk.started_at else None,
        "duration_sec": chunk.duration_sec,
        "overlap_sec": chunk.overlap_sec,
        "diarization_mode": diarization_mode.value,
        "stt_model": stt_model,
        "segments": [
            {
                "id": s.id,
                "chunk_index": s.chunk_index,
                "start_sec": s.start_sec,
                "end_sec": s.end_sec,
                "text": s.text,
                "speaker": s.speaker,
                "confidence": s.confidence,
                "is_overlap": s.is_overlap,
            }
            for s in segs
        ],
    }
