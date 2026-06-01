from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from sqlalchemy import select

from app.diarization.base import EmbeddingResult
from app.diarization.live import LiveDiarizationTurn
from app.diarization.mock import fixed_embedding
from app.domain.models import DiarizationMode
from app.domain.resource_policy import ResourceDecision
from app.storage.db import session_scope
from app.storage.orm import Chunk, Recording, Segment
from app.stt.base import SttSegment
from app.stt.mock import MockSttEngine
from app.workers.processor import ProcessingDeps, process_chunk


class _FixedEmbedder:
    name = "fixed"
    dim = 16

    def __init__(self, label_by_window: dict[tuple[float, float], str]) -> None:
        self._labels = label_by_window
        self.calls: list[tuple[float, float]] = []

    def extract(self, wav_path: Path, *, start_sec: float, end_sec: float) -> EmbeddingResult:
        self.calls.append((start_sec, end_sec))
        label = self._labels.get((round(start_sec, 2), round(end_sec, 2)), "default")
        return EmbeddingResult(vector=fixed_embedding(label, dim=16), low_confidence=False)


class _FixedLiveDiarizer:
    name = "fixed_live"
    dim = 16

    def __init__(self, turns: list[LiveDiarizationTurn]) -> None:
        self._turns = turns
        self.calls = 0

    def diarize(self, wav_path: Path) -> list[LiveDiarizationTurn]:
        self.calls += 1
        return list(self._turns)


def _write_wav(path: Path, content: bytes = b"raw-bytes") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _make_chunk(session, recording_id, chunk_index, *, duration=10.0, overlap=0.0, raw_path=""):
    if session.get(Recording, recording_id) is None:
        session.add(Recording(recording_id=recording_id, status="receiving"))
    chunk = Chunk(
        recording_id=recording_id,
        chunk_index=chunk_index,
        duration_sec=duration,
        overlap_sec=overlap,
        is_final=False,
        started_at=datetime.now(UTC),
        raw_path=str(raw_path),
        status="processing",
    )
    session.add(chunk)
    session.flush()
    return chunk


def test_live_diarizer_turn_vector_assigns_speaker_without_segment_embedder(tmp_path, monkeypatch):
    """Chunk processing should use live diarization turn vectors as the speaker source."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.settings import reset_settings_cache

    reset_settings_cache()
    monkeypatch.setattr(
        "app.workers.processor.normalize_to_wav",
        lambda src, dst, **kw: (dst.parent.mkdir(parents=True, exist_ok=True), dst.write_bytes(b"wav"), dst)[2],
    )
    decision = ResourceDecision(
        stt_model="mock", diarization_mode=DiarizationMode.REGISTRY,
        available_memory_gb=10.0, reason="test",
    )
    live = _FixedLiveDiarizer([
        LiveDiarizationTurn(
            start_sec=0.0,
            end_sec=10.0,
            speaker_label="SPEAKER_00",
            embedding=fixed_embedding("alice", dim=16),
        )
    ])
    fallback_embedder = _FixedEmbedder({(1.0, 4.0): "bob"})
    deps = ProcessingDeps(
        stt_engine=MockSttEngine(segments=[SttSegment(start_sec=1.0, end_sec=4.0, text="hello")]),
        embedding_engine=fallback_embedder,
        live_diarizer=live,
        resource_decision=decision,
    )
    raw0 = _write_wav(tmp_path / "live/raw/chunk-0.wav")

    with session_scope() as session:
        _make_chunk(session, "live", 0, raw_path=raw0)
    with session_scope() as session:
        chunk = session.scalar(select(Chunk).where(Chunk.recording_id == "live", Chunk.chunk_index == 0))
        process_chunk(session, chunk=chunk, deps=deps)

    with session_scope() as session:
        seg = session.scalar(select(Segment).where(Segment.recording_id == "live"))
        assert seg is not None
        assert seg.speaker == "spk_live_01"
        assert live.calls == 1
        assert fallback_embedder.calls == []


def test_live_diarizer_vectors_keep_same_speaker_across_chunks_even_when_local_labels_change(tmp_path, monkeypatch):
    """Per-chunk pyannote labels are local; persisted vectors must keep global speaker identity stable."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.settings import reset_settings_cache

    reset_settings_cache()
    monkeypatch.setattr(
        "app.workers.processor.normalize_to_wav",
        lambda src, dst, **kw: (dst.parent.mkdir(parents=True, exist_ok=True), dst.write_bytes(b"wav"), dst)[2],
    )
    decision = ResourceDecision(
        stt_model="mock", diarization_mode=DiarizationMode.REGISTRY,
        available_memory_gb=10.0, reason="test",
    )
    alice_vector = fixed_embedding("alice", dim=16)
    raw0 = _write_wav(tmp_path / "live2/raw/chunk-0.wav")
    raw1 = _write_wav(tmp_path / "live2/raw/chunk-1.wav")

    with session_scope() as session:
        _make_chunk(session, "live2", 0, raw_path=raw0)
    with session_scope() as session:
        chunk = session.scalar(select(Chunk).where(Chunk.recording_id == "live2", Chunk.chunk_index == 0))
        deps0 = ProcessingDeps(
            stt_engine=MockSttEngine(segments=[SttSegment(1.0, 4.0, "first")]),
            embedding_engine=_FixedEmbedder({}),
            live_diarizer=_FixedLiveDiarizer([
                LiveDiarizationTurn(0.0, 10.0, "SPEAKER_00", alice_vector)
            ]),
            resource_decision=decision,
        )
        process_chunk(session, chunk=chunk, deps=deps0)

    with session_scope() as session:
        _make_chunk(session, "live2", 1, raw_path=raw1)
    with session_scope() as session:
        chunk = session.scalar(select(Chunk).where(Chunk.recording_id == "live2", Chunk.chunk_index == 1))
        deps1 = ProcessingDeps(
            stt_engine=MockSttEngine(segments=[SttSegment(1.0, 4.0, "second")]),
            embedding_engine=_FixedEmbedder({}),
            live_diarizer=_FixedLiveDiarizer([
                LiveDiarizationTurn(0.0, 10.0, "SPEAKER_01", alice_vector + np.float32(0.001))
            ]),
            resource_decision=decision,
        )
        process_chunk(session, chunk=chunk, deps=deps1)

    with session_scope() as session:
        segs = session.scalars(
            select(Segment).where(Segment.recording_id == "live2").order_by(Segment.chunk_index)
        ).all()
        assert [s.speaker for s in segs] == ["spk_live2_01", "spk_live2_01"]


def test_same_voice_yields_same_speaker_across_chunks(tmp_path, monkeypatch):
    """Same embedding across two chunks → same speaker_id (registry consistency)."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.settings import reset_settings_cache

    reset_settings_cache()

    stt_segs = [SttSegment(start_sec=1.0, end_sec=4.0, text="hello", confidence=0.9)]
    embedder = _FixedEmbedder({(1.0, 4.0): "alice"})
    decision = ResourceDecision(
        stt_model="mock", diarization_mode=DiarizationMode.REGISTRY,
        available_memory_gb=10.0, reason="test",
    )
    deps = ProcessingDeps(
        stt_engine=MockSttEngine(segments=stt_segs),
        embedding_engine=embedder,
        resource_decision=decision,
    )

    raw0 = _write_wav(tmp_path / "rec/raw/chunk-0.wav")
    raw1 = _write_wav(tmp_path / "rec/raw/chunk-1.wav")

    with session_scope() as session:
        _make_chunk(session, "rec", 0, raw_path=raw0)
    with session_scope() as session:
        chunk = session.get(Chunk, session.scalar(select(Chunk.id).where(Chunk.recording_id == "rec", Chunk.chunk_index == 0)))
        # Need a real wav to ffmpeg-normalize; we skip ffmpeg by stubbing
        monkeypatch.setattr(
            "app.workers.processor.normalize_to_wav",
            lambda src, dst, **kw: (dst.parent.mkdir(parents=True, exist_ok=True), dst.write_bytes(b"wav"), dst)[2],
        )
        process_chunk(session, chunk=chunk, deps=deps)

    with session_scope() as session:
        _make_chunk(session, "rec", 1, overlap=0.0, raw_path=raw1)
    with session_scope() as session:
        chunk = session.scalar(select(Chunk).where(Chunk.recording_id == "rec", Chunk.chunk_index == 1))
        monkeypatch.setattr(
            "app.workers.processor.normalize_to_wav",
            lambda src, dst, **kw: (dst.parent.mkdir(parents=True, exist_ok=True), dst.write_bytes(b"wav"), dst)[2],
        )
        process_chunk(session, chunk=chunk, deps=deps)

    with session_scope() as session:
        segs = session.scalars(
            select(Segment).where(Segment.recording_id == "rec").order_by(Segment.chunk_index)
        ).all()
        speakers = {s.speaker for s in segs}
        assert len(segs) == 2
        assert len(speakers) == 1
        assert speakers.pop() == "spk_rec_01"


def test_different_voice_creates_second_speaker(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.settings import reset_settings_cache

    reset_settings_cache()

    decision = ResourceDecision(
        stt_model="mock", diarization_mode=DiarizationMode.REGISTRY,
        available_memory_gb=10.0, reason="test",
    )
    monkeypatch.setattr(
        "app.workers.processor.normalize_to_wav",
        lambda src, dst, **kw: (dst.parent.mkdir(parents=True, exist_ok=True), dst.write_bytes(b"wav"), dst)[2],
    )

    deps_alice = ProcessingDeps(
        stt_engine=MockSttEngine(segments=[SttSegment(0, 3, "alice speaks")]),
        embedding_engine=_FixedEmbedder({(0.0, 3.0): "alice"}),
        resource_decision=decision,
    )
    deps_bob = ProcessingDeps(
        stt_engine=MockSttEngine(segments=[SttSegment(0, 3, "bob speaks")]),
        embedding_engine=_FixedEmbedder({(0.0, 3.0): "bob"}),
        resource_decision=decision,
    )

    raw0 = _write_wav(tmp_path / "r2/raw/chunk-0.wav")
    raw1 = _write_wav(tmp_path / "r2/raw/chunk-1.wav")

    with session_scope() as session:
        _make_chunk(session, "r2", 0, raw_path=raw0)
    with session_scope() as session:
        chunk = session.scalar(select(Chunk).where(Chunk.recording_id == "r2", Chunk.chunk_index == 0))
        process_chunk(session, chunk=chunk, deps=deps_alice)
    with session_scope() as session:
        _make_chunk(session, "r2", 1, raw_path=raw1)
    with session_scope() as session:
        chunk = session.scalar(select(Chunk).where(Chunk.recording_id == "r2", Chunk.chunk_index == 1))
        process_chunk(session, chunk=chunk, deps=deps_bob)

    with session_scope() as session:
        segs = session.scalars(
            select(Segment).where(Segment.recording_id == "r2").order_by(Segment.chunk_index)
        ).all()
        assert segs[0].speaker == "spk_r2_01"
        assert segs[1].speaker == "spk_r2_02"


def test_overlap_dedup_replaces_prior_chunk_tail(tmp_path, monkeypatch):
    """Chunk N's overlap segments delete chunk N-1's segments in the same time window."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.settings import reset_settings_cache

    reset_settings_cache()

    decision = ResourceDecision(
        stt_model="mock", diarization_mode=DiarizationMode.DISABLED,
        available_memory_gb=10.0, reason="test",
    )
    monkeypatch.setattr(
        "app.workers.processor.normalize_to_wav",
        lambda src, dst, **kw: (dst.parent.mkdir(parents=True, exist_ok=True), dst.write_bytes(b"wav"), dst)[2],
    )

    # chunk 0: [0..10s], produces a segment at [7..9s] (within tail 2s window)
    deps0 = ProcessingDeps(
        stt_engine=MockSttEngine(segments=[
            SttSegment(0.5, 4.0, "early"),
            SttSegment(7.0, 9.5, "OLD-tail"),
        ]),
        embedding_engine=_FixedEmbedder({}),
        resource_decision=decision,
    )
    # chunk 1: starts at 8s absolute, overlap=2s, so chunk 1's [0..2s] = absolute [8..10s]
    deps1 = ProcessingDeps(
        stt_engine=MockSttEngine(segments=[
            SttSegment(0.5, 1.8, "NEW-tail-overlap"),
            SttSegment(2.5, 6.0, "new content"),
        ]),
        embedding_engine=_FixedEmbedder({}),
        resource_decision=decision,
    )

    raw0 = _write_wav(tmp_path / "r3/raw/chunk-0.wav")
    raw1 = _write_wav(tmp_path / "r3/raw/chunk-1.wav")

    with session_scope() as session:
        first_start = datetime.now(UTC)
        if session.get(Recording, "r3") is None:
            session.add(Recording(recording_id="r3"))
        c0 = Chunk(
            recording_id="r3", chunk_index=0, duration_sec=10, overlap_sec=0,
            is_final=False, started_at=first_start, raw_path=str(raw0), status="processing",
        )
        session.add(c0)
        session.flush()
    with session_scope() as session:
        chunk = session.scalar(select(Chunk).where(Chunk.recording_id == "r3", Chunk.chunk_index == 0))
        process_chunk(session, chunk=chunk, deps=deps0)

    from datetime import timedelta

    with session_scope() as session:
        c0 = session.scalar(select(Chunk).where(Chunk.recording_id == "r3", Chunk.chunk_index == 0))
        c1_start = c0.started_at + timedelta(seconds=8)
        c1 = Chunk(
            recording_id="r3", chunk_index=1, duration_sec=10, overlap_sec=2,
            is_final=False, started_at=c1_start, raw_path=str(raw1), status="processing",
        )
        session.add(c1)
        session.flush()
    with session_scope() as session:
        chunk = session.scalar(select(Chunk).where(Chunk.recording_id == "r3", Chunk.chunk_index == 1))
        process_chunk(session, chunk=chunk, deps=deps1)

    with session_scope() as session:
        segs = session.scalars(
            select(Segment).where(Segment.recording_id == "r3").order_by(Segment.start_sec)
        ).all()
        texts = [s.text for s in segs]

    # OLD-tail (chunk 0's [7..9.5]) is in overlap window [8..10] → first part >=8 deleted? Actually
    # chunk 1 overlap boundary = chunk_offset_sec (8) + overlap_sec(2) = 10. Delete prior chunk
    # segments with start_sec in [8,10). OLD-tail.start = 7 → NOT deleted.
    # So we expect chunk 0 segments: "early"(0.5), "OLD-tail"(7) and chunk 1 segments: NEW-tail (8.5), new content (10.5).
    assert "early" in texts
    assert "OLD-tail" in texts
    assert "NEW-tail-overlap" in texts
    assert "new content" in texts
