from app.stt.whisper_cpp import WhisperCppNotConfiguredError
from app.workers.runner import _worker_error_code


def test_worker_error_code_identifies_missing_stt_model():
    exc = WhisperCppNotConfiguredError(
        "model file not found: /models/ggml-base-q5_0.bin. Build whisper.cpp and download model."
    )

    assert _worker_error_code(exc) == "STT_MODEL_NOT_FOUND"


def test_worker_error_code_identifies_unconfigured_stt_engine():
    exc = WhisperCppNotConfiguredError("WHISPER_CPP_BIN is empty")

    assert _worker_error_code(exc) == "STT_ENGINE_NOT_CONFIGURED"
