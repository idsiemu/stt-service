from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


# --- enum-like string constraints, kept simple as VARCHAR for portability ---

RECORDING_STATUSES = ("created", "receiving", "processing", "completed", "failed")
CHUNK_STATUSES = ("queued", "processing", "completed", "failed")
JOB_STATUSES = ("pending", "processing", "completed", "failed")
JOB_KINDS = ("chunk_stt", "finalize_pyannote")


class UserAccount(Base):
    __tablename__ = "user_accounts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)

    recordings: Mapped[list[Recording]] = relationship(back_populates="user", cascade="all, delete-orphan")
    llm_connections: Mapped[list[LlmConnection]] = relationship(back_populates="user", cascade="all, delete-orphan")
    oauth_device_flows: Mapped[list[OAuthDeviceFlow]] = relationship(back_populates="user", cascade="all, delete-orphan")


class Recording(Base):
    __tablename__ = "recordings"

    recording_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=True, index=True)
    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="created", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    diarization_finalized_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    meta: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    user: Mapped[UserAccount] = relationship(back_populates="recordings")
    chunks: Mapped[list[Chunk]] = relationship(back_populates="recording", cascade="all, delete-orphan")


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("recording_id", "chunk_index", name="uq_chunks_recording_index"),
        Index("ix_chunks_recording_status", "recording_id", "status"),
        Index("ix_chunks_user_recording_index", "user_id", "recording_id", "chunk_index"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    recording_id: Mapped[str] = mapped_column(String(64), ForeignKey("recordings.recording_id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=True, index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_sec: Mapped[float] = mapped_column(Float, nullable=False, default=10.0)
    overlap_sec: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    is_final: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    raw_path: Mapped[str] = mapped_column(String(512), nullable=False)
    wav_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_chunk_id: Mapped[str | None] = mapped_column(String(128), nullable=True)

    recording: Mapped[Recording] = relationship(back_populates="chunks")


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_status_created", "status", "created_at"),
        Index("ix_jobs_recording_chunk", "recording_id", "chunk_index"),
        Index("ix_jobs_user_status_created", "user_id", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=True, index=True)
    recording_id: Mapped[str] = mapped_column(String(64), nullable=False)
    chunk_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    claimed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)


class Segment(Base):
    __tablename__ = "segments"
    __table_args__ = (
        Index("ix_segments_recording_start", "recording_id", "start_sec"),
        Index("ix_segments_recording_chunk", "recording_id", "chunk_index"),
        Index("ix_segments_user_recording_start", "user_id", "recording_id", "start_sec"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    recording_id: Mapped[str] = mapped_column(String(64), ForeignKey("recordings.recording_id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=True, index=True)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    start_sec: Mapped[float] = mapped_column(Float, nullable=False)
    end_sec: Mapped[float] = mapped_column(Float, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    speaker: Mapped[str | None] = mapped_column(String(64), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    is_overlap: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)


class VoiceProfile(Base):
    __tablename__ = "voice_profiles"
    __table_args__ = (
        UniqueConstraint("recording_id", "speaker_id", name="uq_voice_profiles_recording_speaker"),
        Index("ix_voice_profiles_user_recording", "user_id", "recording_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=True, index=True)
    recording_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    speaker_id: Mapped[str] = mapped_column(String(64), nullable=False)
    centroid: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    dim: Mapped[int] = mapped_column(Integer, nullable=False)
    sample_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)


class Event(Base):
    """SSE event log for resumable subscription."""

    __tablename__ = "events"
    __table_args__ = (
        Index("ix_events_recording_id", "recording_id", "id"),
        Index("ix_events_user_recording_id", "user_id", "recording_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=True, index=True)
    recording_id: Mapped[str] = mapped_column(String(64), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)


class LlmConnection(Base):
    __tablename__ = "llm_connections"
    __table_args__ = (Index("ix_llm_connections_user_status", "user_id", "status"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    account_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="connected")
    encrypted_access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    encrypted_api_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    scopes: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    user: Mapped[UserAccount] = relationship(back_populates="llm_connections")


class OAuthDeviceFlow(Base):
    __tablename__ = "oauth_device_flows"
    __table_args__ = (
        Index("ix_oauth_device_flows_user_status", "user_id", "status"),
        Index("ix_oauth_device_flows_expires", "expires_at"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    encrypted_device_auth_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_code: Mapped[str] = mapped_column(String(64), nullable=False)
    verification_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    interval_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    llm_connection_id: Mapped[str | None] = mapped_column(String(32), ForeignKey("llm_connections.id", ondelete="SET NULL"), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    user: Mapped[UserAccount] = relationship(back_populates="oauth_device_flows")


class MeetingSummary(Base):
    __tablename__ = "meeting_summaries"
    __table_args__ = (Index("ix_meeting_summaries_user_recording", "user_id", "recording_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(32), ForeignKey("user_accounts.id", ondelete="CASCADE"), nullable=False, index=True)
    recording_id: Mapped[str] = mapped_column(String(64), ForeignKey("recordings.recording_id", ondelete="CASCADE"), nullable=False)
    llm_connection_id: Mapped[str] = mapped_column(String(32), ForeignKey("llm_connections.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    model: Mapped[str] = mapped_column(String(128), nullable=False)
    summary_type: Mapped[str] = mapped_column(String(64), nullable=False)
    markdown: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
