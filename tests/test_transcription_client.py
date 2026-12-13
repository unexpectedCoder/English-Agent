"""OpenAI-compatible transcriber behaviour, exercised with a mock transport."""

import httpx
import pytest

from app.config import Settings
from app.llm.transcription import (
    UNAVAILABLE_DETAIL,
    OpenAITranscriber,
    TranscriptionConfigError,
    TranscriptionError,
    filename_for,
)


def make_settings(**overrides) -> Settings:
    values = {
        "llm_base_url": "http://fake.local/v1",
        "llm_api_key": "key",
        "llm_model": "fake-model",
        "llm_timeout_seconds": 5.0,
        "llm_max_attempts": 3,
        "llm_retry_backoff_seconds": 0.0,
        "llm_json_mode": True,
        "llm_temperature_mode": "auto",
        "llm_temperature_value": None,
        "drill_ttl_hours": 48,
        "drill_min_response_words": 4,
        "transcribe_model": "whisper-1",
        "transcribe_base_url": "http://fake.local/v1",
        "transcribe_timeout_seconds": 5.0,
    }
    values.update(overrides)
    return Settings(**values)


def make_transcriber(handler, **settings_overrides) -> OpenAITranscriber:
    transport = httpx.MockTransport(handler)
    return OpenAITranscriber(
        make_settings(**settings_overrides),
        http_client=httpx.Client(transport=transport),
    )


def transcribe(client: OpenAITranscriber) -> str:
    return client.transcribe(
        audio=b"audio-bytes",
        filename="answer.webm",
        content_type="audio/webm",
    )


def test_sends_multipart_request_and_returns_text():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = request.content
        return httpx.Response(200, json={"text": "A clear answer."})

    transcript = transcribe(make_transcriber(handler))

    assert transcript == "A clear answer."
    assert captured["url"].endswith("/audio/transcriptions")
    assert captured["headers"]["authorization"] == "Bearer key"
    assert b'name="model"' in captured["body"]
    assert b"whisper-1" in captured["body"]
    assert b'name="file"' in captured["body"]
    assert b"audio/webm" in captured["body"]
    assert b"audio-bytes" in captured["body"]


def test_transcribe_base_url_falls_back_to_llm_base_url():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(200, json={"text": "ok"})

    client = make_transcriber(handler, transcribe_base_url="")
    transcribe(client)

    assert captured["url"].startswith("http://fake.local/v1/audio/")


def test_missing_model_fails_before_network():
    client = make_transcriber(
        lambda request: httpx.Response(200, json={"text": "unused"}),
        transcribe_model="",
    )

    with pytest.raises(TranscriptionConfigError):
        transcribe(client)


def test_missing_base_url_fails_before_network():
    client = make_transcriber(
        lambda request: httpx.Response(200, json={"text": "unused"}),
        transcribe_base_url="",
        llm_base_url="",
    )

    with pytest.raises(TranscriptionConfigError):
        transcribe(client)


def test_provider_error_hides_body():
    client = make_transcriber(
        lambda request: httpx.Response(400, text="SECRET detail")
    )

    with pytest.raises(TranscriptionError) as excinfo:
        transcribe(client)

    assert str(excinfo.value) == UNAVAILABLE_DETAIL
    assert "SECRET" not in str(excinfo.value)


def test_transport_failure_is_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    with pytest.raises(TranscriptionError):
        transcribe(make_transcriber(handler))


def test_timeout_is_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("slow")

    with pytest.raises(TranscriptionError):
        transcribe(make_transcriber(handler))


def test_unexpected_envelope_is_unavailable():
    client = make_transcriber(
        lambda request: httpx.Response(200, text="<html>oops</html>")
    )

    with pytest.raises(TranscriptionError):
        transcribe(client)


def test_missing_text_field_is_unavailable():
    client = make_transcriber(
        lambda request: httpx.Response(200, json={"other": "value"})
    )

    with pytest.raises(TranscriptionError):
        transcribe(client)


def test_empty_text_is_returned_for_the_endpoint_to_handle():
    client = make_transcriber(
        lambda request: httpx.Response(200, json={"text": "   "})
    )

    assert transcribe(client) == "   "


@pytest.mark.parametrize(
    "content_type,filename",
    [
        ("audio/webm", "answer.webm"),
        ("audio/ogg", "answer.ogg"),
        ("audio/mp4", "answer.m4a"),
        ("audio/wav", "answer.wav"),
        ("audio/mpeg", "answer.mp3"),
    ],
)
def test_filename_for(content_type, filename):
    assert filename_for(content_type) == filename
