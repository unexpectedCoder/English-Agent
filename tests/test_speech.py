"""Speech output: the ``/speak`` endpoint and its failure handling.

Actual audio playback needs a device; these tests cover the server contract
and stay offline by overriding the synthesizer dependency.
"""

import json
import re
from dataclasses import replace

import httpx

from app.llm.speech import (
    NOT_CONFIGURED_DETAIL,
    UNAVAILABLE_DETAIL,
    OpenAISpeechSynthesizer,
)
from app.main import app, get_settings, get_speech
from tests.fake_speech import AUDIO

_CYRILLIC = re.compile(r"[\u0400-\u04FF]")


def _post_speak(client, text: str):
    return client.post("/speak", json={"text": text})


def test_speak_returns_provider_audio(client, fake_speech):
    response = _post_speak(client, "Added expression. On the whole.")

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("audio/mpeg")
    assert response.content == AUDIO
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-speech-speed"] == "0.85"
    assert fake_speech.calls == [{"text": "Added expression. On the whole."}]
    assert not _CYRILLIC.search(response.headers["content-type"])


def test_speak_reports_a_configured_speed(client, fake_speech, settings):
    app.dependency_overrides[get_settings] = lambda: replace(
        settings, tts_speed=0.5
    )

    response = _post_speak(client, "Hello.")

    assert response.headers["x-speech-speed"] == "0.5"


def test_speak_reports_normal_speed_when_speed_is_unset(
    client, fake_speech, settings
):
    app.dependency_overrides[get_settings] = lambda: replace(
        settings, tts_speed=None
    )

    response = _post_speak(client, "Hello.")

    assert response.headers["x-speech-speed"] == "1"


def test_speak_strips_surrounding_whitespace(client, fake_speech):
    _post_speak(client, "  Hello there.  ")

    assert fake_speech.calls[0]["text"] == "Hello there."


def test_blank_speech_text_is_unprocessable(client, fake_speech):
    response = _post_speak(client, "   ")

    assert response.status_code == 422
    assert not _CYRILLIC.search(response.text)
    assert fake_speech.calls == []


def test_overlong_speech_text_is_rejected(client, fake_speech):
    response = _post_speak(client, "a" * 1201)

    assert response.status_code == 422
    assert fake_speech.calls == []


def test_speech_is_disabled_when_model_is_unset(client, settings):
    unconfigured = OpenAISpeechSynthesizer(replace(settings, tts_model=""))
    app.dependency_overrides[get_speech] = lambda: unconfigured

    response = _post_speak(client, "Hello.")

    assert response.status_code == 503
    assert response.json()["detail"] == NOT_CONFIGURED_DETAIL
    assert response.headers["x-speech-speed"] == "0.85"
    assert not _CYRILLIC.search(response.text)


def test_speech_provider_error_is_503_without_leaking(client, settings):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="SECRET provider detail and key")

    failing = OpenAISpeechSynthesizer(
        settings,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    app.dependency_overrides[get_speech] = lambda: failing

    response = _post_speak(client, "Hello.")

    assert response.status_code == 503
    assert response.json()["detail"] == UNAVAILABLE_DETAIL
    assert response.headers["x-speech-speed"] == "0.85"
    assert "SECRET" not in response.text
    assert "provider detail" not in response.text
    assert not _CYRILLIC.search(response.text)


def test_speech_client_sends_expected_request(settings):
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["payload"] = json.loads(request.content)
        captured["authorization"] = request.headers.get("authorization")
        return httpx.Response(200, content=AUDIO)

    synthesizer = OpenAISpeechSynthesizer(
        settings,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    assert synthesizer.synthesize(text="Hello.") == AUDIO
    assert captured["url"] == "http://fake.local/v1/audio/speech"
    assert captured["authorization"] == "Bearer test-key"
    assert captured["payload"] == {
        "model": "fake-tts-model",
        "input": "Hello.",
        "voice": "alloy",
        "response_format": "mp3",
    }


def test_speech_speed_is_applied_client_side_not_by_the_provider(settings):
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["payload"] = json.loads(request.content)
        return httpx.Response(200, content=AUDIO)

    synthesizer = OpenAISpeechSynthesizer(
        replace(settings, tts_speed=2.0),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )

    synthesizer.synthesize(text="Hello.")

    assert "speed" not in captured["payload"]


def test_empty_provider_audio_is_503(client, settings):
    synthesizer = OpenAISpeechSynthesizer(
        settings,
        http_client=httpx.Client(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, content=b"")
            )
        ),
    )
    app.dependency_overrides[get_speech] = lambda: synthesizer

    response = _post_speak(client, "Hello.")

    assert response.status_code == 503
    assert response.json()["detail"] == UNAVAILABLE_DETAIL
    assert response.headers["x-speech-speed"] == "0.85"
