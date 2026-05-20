from __future__ import annotations

import hashlib
from pathlib import Path

from app.stt.base import SttEngine, SttSegment


class MockSttEngine(SttEngine):
    """Deterministic mock for tests. Returns synthetic segments based on file size."""

    name = "mock"

    def __init__(self, segments: list[SttSegment] | None = None) -> None:
        self._fixed_segments = segments

    def transcribe(
        self,
        wav_path: Path,
        *,
        model: str,
        language: str = "ko",
        timeout_sec: int = 30,
    ) -> list[SttSegment]:
        if self._fixed_segments is not None:
            return list(self._fixed_segments)

        if not wav_path.exists():
            return []

        digest = hashlib.sha1(wav_path.read_bytes()).hexdigest()[:8]
        return [
            SttSegment(start_sec=0.0, end_sec=2.5, text=f"segment-a-{digest}", confidence=0.9),
            SttSegment(start_sec=2.7, end_sec=5.5, text=f"segment-b-{digest}", confidence=0.85),
            SttSegment(start_sec=5.8, end_sec=9.5, text=f"segment-c-{digest}", confidence=0.92),
        ]
