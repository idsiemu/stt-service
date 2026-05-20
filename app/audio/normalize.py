from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


class FfmpegNotFoundError(RuntimeError):
    pass


class FfmpegFailureError(RuntimeError):
    def __init__(self, message: str, stderr: str, returncode: int) -> None:
        super().__init__(message)
        self.stderr = stderr
        self.returncode = returncode


def normalize_to_wav(
    src: Path,
    dst: Path,
    *,
    sample_rate: int = 16000,
    channels: int = 1,
    timeout_sec: int = 30,
    ffmpeg_bin: str | None = None,
) -> Path:
    """Convert any audio file to mono 16kHz pcm_s16le wav.

    Returns the destination path. Raises FfmpegFailureError on non-zero exit.
    """
    binary = ffmpeg_bin or shutil.which("ffmpeg")
    if not binary:
        raise FfmpegNotFoundError("ffmpeg not found in PATH")

    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        binary,
        "-y",
        "-hide_banner",
        "-loglevel", "error",
        "-i", str(src),
        "-ac", str(channels),
        "-ar", str(sample_rate),
        "-acodec", "pcm_s16le",
        str(dst),
    ]
    try:
        result = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired as e:
        raise FfmpegFailureError("ffmpeg timed out", stderr=str(e), returncode=-1) from e

    if result.returncode != 0:
        raise FfmpegFailureError(
            f"ffmpeg exited {result.returncode}",
            stderr=result.stderr.decode("utf-8", errors="replace"),
            returncode=result.returncode,
        )
    return dst
