from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np


@dataclass(frozen=True)
class EmbeddingResult:
    vector: np.ndarray  # float32, shape (dim,)
    low_confidence: bool = False


class EmbeddingEngine(Protocol):
    name: str
    dim: int

    def extract(
        self,
        wav_path: Path,
        *,
        start_sec: float,
        end_sec: float,
    ) -> EmbeddingResult:
        ...
