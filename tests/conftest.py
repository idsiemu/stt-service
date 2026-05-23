from __future__ import annotations

import os
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient

# Ensure tests use the recording_test DB by setting TESTING before importing app
os.environ["TESTING"] = "true"

from app.main import create_app  # noqa: E402
from app.settings import reset_settings_cache  # noqa: E402
from app.storage.db import get_engine, reset_engine, session_scope  # noqa: E402
from app.storage.orm import Base  # noqa: E402
from app.workers.events import reset_event_bus  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _configure_settings(tmp_path_factory: pytest.TempPathFactory):
    reset_settings_cache()
    # Tests write chunks under a tmp data dir
    tmp_data = tmp_path_factory.mktemp("data")
    os.environ["DATA_DIR"] = str(tmp_data)
    os.environ["TESTING"] = "true"
    reset_settings_cache()
    yield
    reset_settings_cache()


@pytest.fixture(autouse=True)
def _clean_database() -> Generator[None, None, None]:
    """Recreate schema before each test using the recording_test DB."""
    os.environ.pop("API_TOKEN", None)
    reset_settings_cache()
    reset_engine()
    engine = get_engine()
    # Drop and recreate all tables for isolation
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    reset_event_bus()
    yield
    reset_event_bus()


@pytest.fixture
def client() -> TestClient:
    client = TestClient(create_app())
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "test-user@example.com",
            "password": "secret-pass-123",
            "password_confirm": "secret-pass-123",
        },
    )
    assert resp.status_code == 201, resp.text
    client.headers.update({"Authorization": f"Bearer {resp.json()['access_token']}"})
    return client


@pytest.fixture
def db_session() -> Generator:
    with session_scope() as session:
        yield session
