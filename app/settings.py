from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    database_url: str = "mysql+pymysql://recording:recordinguser@127.0.0.1:3306/recording?charset=utf8mb4"
    test_database_url: str = "mysql+pymysql://recording:recordinguser@127.0.0.1:3306/recording_test?charset=utf8mb4"

    data_dir: Path = Path("./data")
    max_chunk_bytes: int = 5 * 1024 * 1024

    default_chunk_duration_sec: float = 10.0
    default_overlap_sec: float = 2.0

    whisper_cpp_bin: str = ""
    whisper_model_dir: str = ""
    whisper_default_model: str = "large-v3-q5_0"
    whisper_lang: str = "ko"
    stt_timeout_sec: int = 30

    diarization_mode: str = "registry+finalize"
    diarization_threshold: float = 0.7
    embedding_ema_alpha: float = 0.1

    hf_token: str = ""

    jwt_secret_key: str = "dev-only-change-me"
    jwt_expires_minutes: int = 60 * 24 * 30
    llm_token_encryption_key: str = "dev-only-llm-key"

    worker_concurrency: int = 1
    worker_poll_interval_sec: float = 1.0
    job_max_attempts: int = 3

    force_stt_model: str = ""
    force_diarization_mode: str = ""

    log_level: str = "INFO"

    testing: bool = Field(default=False)

    @property
    def active_database_url(self) -> str:
        return self.test_database_url if self.testing else self.database_url

    def chunks_dir(self, recording_id: str) -> Path:
        return self.data_dir / "recordings" / recording_id / "chunks"


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings_cache() -> None:
    global _settings
    _settings = None
