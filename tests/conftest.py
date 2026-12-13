"""Test setup: isolated in-memory database and a fake LLM provider."""

import os
from collections.abc import Iterator

# Must be set before ``app.main`` is imported, because it creates tables at
# import time using the configured database URL.
os.environ["DATABASE_URL"] = "sqlite://"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings, get_settings
from app.database import Base, get_db
from app.main import app, get_llm_client, get_speech, get_transcriber
from tests.fake_llm import FakeLLMClient
from tests.fake_speech import FakeSpeechSynthesizer
from tests.fake_transcriber import FakeTranscriber


@pytest.fixture()
def engine():
    """A fresh in-memory SQLite database per test."""
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(test_engine)
    yield test_engine
    Base.metadata.drop_all(test_engine)
    test_engine.dispose()


@pytest.fixture()
def session_factory(engine):
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture()
def db(session_factory) -> Iterator[Session]:
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def settings() -> Settings:
    return Settings(
        llm_base_url="http://fake.local/v1",
        llm_api_key="test-key",
        llm_model="fake-model",
        llm_timeout_seconds=5.0,
        llm_max_attempts=3,
        llm_retry_backoff_seconds=0.0,
        llm_json_mode=True,
        llm_temperature_mode="auto",
        llm_temperature_value=None,
        drill_ttl_hours=48,
        drill_min_response_words=4,
        transcribe_model="fake-transcribe-model",
        transcribe_base_url="http://fake.local/v1",
        transcribe_timeout_seconds=5.0,
        tts_model="fake-tts-model",
        tts_base_url="http://fake.local/v1",
        tts_timeout_seconds=5.0,
        tts_voice="alloy",
    )


@pytest.fixture()
def fake_llm() -> FakeLLMClient:
    return FakeLLMClient()


@pytest.fixture()
def fake_transcriber() -> FakeTranscriber:
    return FakeTranscriber()


@pytest.fixture()
def fake_speech() -> FakeSpeechSynthesizer:
    return FakeSpeechSynthesizer()


@pytest.fixture()
def client(session_factory, settings, fake_llm, fake_transcriber, fake_speech):
    def override_get_db():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_llm_client] = lambda: fake_llm
    app.dependency_overrides[get_transcriber] = lambda: fake_transcriber
    app.dependency_overrides[get_speech] = lambda: fake_speech

    with TestClient(app) as test_client:
        yield test_client

    app.dependency_overrides.clear()
