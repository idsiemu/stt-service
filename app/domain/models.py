from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class RecordingStatus(StrEnum):
    CREATED = "created"
    RECEIVING = "receiving"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class ChunkStatus(StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class DiarizationMode(StrEnum):
    DISABLED = "disabled"
    REGISTRY = "registry"
    REGISTRY_FINALIZE = "registry+finalize"


class TranscriptSegment(BaseModel):
    id: int | None = None
    chunk_index: int
    start_sec: float
    end_sec: float
    text: str
    speaker: str | None = None
    confidence: float | None = None
    is_overlap: bool = False


class ChunkResult(BaseModel):
    recording_id: str
    chunk_index: int
    status: ChunkStatus
    received_at: datetime
    processed_at: datetime | None = None
    started_at: datetime
    duration_sec: float
    overlap_sec: float
    diarization_mode: DiarizationMode
    stt_model: str
    segments: list[TranscriptSegment] = Field(default_factory=list)


class SpeakerSummary(BaseModel):
    speaker_id: str
    first_seen_sec: float
    segment_count: int


class RecordingSummary(BaseModel):
    recording_id: str
    status: RecordingStatus
    created_at: datetime
    finalized_at: datetime | None = None
    diarization_finalized_at: datetime | None = None
    total_chunks_received: int
    chunks_completed: int
    chunks_failed: int
    speakers: list[SpeakerSummary]
    stt_model: str
    diarization_mode: DiarizationMode


class ChunkUploadResponse(BaseModel):
    recording_id: str
    chunk_index: int
    status: ChunkStatus
    request_id: str


class FinalizeResponse(BaseModel):
    recording_id: str
    status: str
    missing_chunks: list[int]
    request_id: str
