from __future__ import annotations

import json
import subprocess
from pathlib import Path

from app.stt.base import SttEngine, SttSegment


class WhisperCppNotConfiguredError(RuntimeError):
    pass


class WhisperCppFailureError(RuntimeError):
    def __init__(self, message: str, stderr: str, returncode: int) -> None:
        super().__init__(message)
        self.stderr = stderr
        self.returncode = returncode


class WhisperCppEngine(SttEngine):
    """Subprocess adapter for whisper.cpp.

    Real model files are not auto-downloaded. Expects user to build whisper.cpp
    and place ggml-{model}.bin under WHISPER_MODEL_DIR.
    """

    name = "whisper_cpp"

    def __init__(self, binary: str, model_dir: Path) -> None:
        if not binary:
            raise WhisperCppNotConfiguredError("WHISPER_CPP_BIN is empty")
        self.binary = binary
        self.model_dir = Path(model_dir)

    def model_path(self, model: str) -> Path:
        return self.model_dir / f"ggml-{model}.bin"

    def transcribe(
        self,
        wav_path: Path,
        *,
        model: str,
        language: str = "ko",
        timeout_sec: int = 30,
    ) -> list[SttSegment]:
        model_path = self.model_path(model)
        if not model_path.exists():
            raise WhisperCppNotConfiguredError(
                f"model file not found: {model_path}. Build whisper.cpp and download model."
            )

        # whisper-cli writes <wav_path>.json next to the wav
        cmd = [
            self.binary,
            "-m", str(model_path),
            "-f", str(wav_path),
            "-l", language,
            "-of", str(wav_path),  # output prefix
            "--output-json",
            "-nt", "-np",
        ]
        try:
            result = subprocess.run(
                cmd,
                check=False,
                capture_output=True,
                timeout=timeout_sec,
            )
        except subprocess.TimeoutExpired as e:
            raise WhisperCppFailureError(
                "whisper.cpp timed out", stderr=str(e), returncode=-1
            ) from e

        if result.returncode != 0:
            raise WhisperCppFailureError(
                f"whisper.cpp exited {result.returncode}",
                stderr=result.stderr.decode("utf-8", errors="replace"),
                returncode=result.returncode,
            )

        json_path = wav_path.with_suffix(wav_path.suffix + ".json")
        if not json_path.exists():
            # Try alternate naming convention
            json_path = Path(str(wav_path) + ".json")
        if not json_path.exists():
            raise WhisperCppFailureError(
                f"expected JSON output not found near {wav_path}",
                stderr=result.stderr.decode("utf-8", errors="replace"),
                returncode=0,
            )

        data = json.loads(json_path.read_text(encoding="utf-8"))
        return _parse_whisper_json(data)


def _parse_whisper_json(data: dict) -> list[SttSegment]:
    segs = data.get("transcription") or data.get("segments") or []
    out: list[SttSegment] = []
    for s in segs:
        offsets = s.get("offsets") or {}
        start_ms = offsets.get("from")
        end_ms = offsets.get("to")
        if start_ms is None:
            start_ms = int(float(s.get("start", 0)) * 1000)
        if end_ms is None:
            end_ms = int(float(s.get("end", 0)) * 1000)
        text = (s.get("text") or "").strip()
        if not text:
            continue
        out.append(
            SttSegment(
                start_sec=start_ms / 1000.0,
                end_sec=end_ms / 1000.0,
                text=text,
                confidence=None,
            )
        )
    return out
