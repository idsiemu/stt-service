from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class DiarizationTurn:
    start_sec: float
    end_sec: float
    speaker_id: str


class FinalizeDiarizer(Protocol):
    name: str

    def diarize_concat(self, wav_path: Path) -> list[DiarizationTurn]:
        ...


class MockFinalizeDiarizer:
    """For tests. Returns supplied turns deterministically."""

    name = "mock_finalize"

    def __init__(self, turns: list[DiarizationTurn]) -> None:
        self._turns = list(turns)

    def diarize_concat(self, wav_path: Path) -> list[DiarizationTurn]:  # noqa: ARG002
        return list(self._turns)


class PyannoteFinalizeDiarizer:
    """Real pyannote 3.1 adapter. Requires HF_TOKEN and pyannote.audio install.

    Deferred until user approval. The class is importable but raises on use until configured.
    """

    name = "pyannote_3.1"

    def __init__(self, hf_token: str) -> None:
        if not hf_token:
            raise RuntimeError("HF_TOKEN required for pyannote diarization")
        self.hf_token = hf_token
        self._pipeline = None

    def _load(self):
        if self._pipeline is None:
            try:
                from pyannote.audio import Pipeline  # type: ignore
            except ImportError as e:
                raise RuntimeError(
                    "pyannote.audio not installed; install ml extras after user approval"
                ) from e
            self._pipeline = Pipeline.from_pretrained(
                "pyannote/speaker-diarization-3.1",
                use_auth_token=self.hf_token,
            )
        return self._pipeline

    def diarize_concat(self, wav_path: Path) -> list[DiarizationTurn]:
        pipeline = self._load()
        annotation = pipeline(str(wav_path))
        turns: list[DiarizationTurn] = []
        for turn, _, label in annotation.itertracks(yield_label=True):
            turns.append(
                DiarizationTurn(
                    start_sec=float(turn.start),
                    end_sec=float(turn.end),
                    speaker_id=str(label),
                )
            )
        return turns
