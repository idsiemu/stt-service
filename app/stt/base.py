from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class SttSegment:
    start_sec: float
    end_sec: float
    text: str
    confidence: float | None = None


class SttEngine(Protocol):
    name: str

    def transcribe(
        self,
        wav_path: Path,
        *,
        model: str,
        language: str = "ko",
        timeout_sec: int = 30,
    ) -> list[SttSegment]:
        ...
