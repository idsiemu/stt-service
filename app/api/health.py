from __future__ import annotations

import shutil

import psutil
from fastapi import APIRouter, Response, status
from sqlalchemy import text

from app.settings import get_settings
from app.storage.db import get_engine

router = APIRouter()


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz")
def readyz(response: Response) -> dict[str, object]:
    settings = get_settings()
    checks: dict[str, object] = {}

    checks["ffmpeg"] = shutil.which("ffmpeg") is not None

    checks["whisper_cpp_bin"] = bool(settings.whisper_cpp_bin) and shutil.which(settings.whisper_cpp_bin) is not None
    checks["whisper_model_loaded"] = _whisper_model_exists(settings)

    try:
        engine = get_engine()
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        checks["mysql"] = True
    except Exception:
        checks["mysql"] = False

    try:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        test_file = settings.data_dir / ".write-test"
        test_file.write_text("ok")
        test_file.unlink()
        checks["data_dir_writable"] = True
    except Exception:
        checks["data_dir_writable"] = False

    # embedding_model_ready: model is lazily loaded; mark true if no explicit failure
    checks["embedding_model_ready"] = True

    vm = psutil.virtual_memory()
    checks["available_memory_gb"] = round(vm.available / (1024**3), 2)
    checks["active_stt_model"] = settings.whisper_default_model
    checks["diarization_mode"] = settings.diarization_mode

    all_required_ok = all(
        bool(checks[k])
        for k in ("ffmpeg", "mysql", "data_dir_writable", "embedding_model_ready")
    )
    if not all_required_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return checks


def _whisper_model_exists(settings) -> bool:
    if not settings.whisper_model_dir:
        return False
    from pathlib import Path

    model_dir = Path(settings.whisper_model_dir)
    if not model_dir.exists():
        return False
    expected = model_dir / f"ggml-{settings.whisper_default_model}.bin"
    return expected.exists()
