"""Voice intake: the drill-free ``POST /transcribe`` endpoint.

Microphone capture and MediaRecorder need a real browser; these tests cover
the server contract only and stay offline by overriding the transcriber.
"""

import re
from dataclasses import replace

import httpx

import app.main as main_module
from app.llm.transcription import OpenAITranscriber
from app.main import app, get_transcriber

_CYRILLIC = re.compile(r"[\u0400-\u04FF]")

AUDIO = b"\x1aE\xdf\xa3fake-webm-audio"
TRANSCRIPT = "on the whole, I heard it in a meeting"


def _post_audio(client, data=AUDIO, content_type="audio/webm"):
    return client.post(
        "/transcribe",
        content=data,
        headers={"Content-Type": content_type},
    )


def test_transcribe_input_returns_transcript_without_a_drill(
    client, fake_transcriber
):
    fake_transcriber.transcript = TRANSCRIPT

    response = _post_audio(client)

    assert response.status_code == 200, response.text
    assert response.json() == {"transcript": TRANSCRIPT}
    assert not _CYRILLIC.search(response.text)

    call = fake_transcriber.calls[0]
    assert call["content_type"] == "audio/webm"
    assert call["filename"] == "answer.webm"
    assert call["audio_size"] == len(AUDIO)
    # Nothing is created or persisted by transcription itself.
    assert client.get("/items").json() == []


def test_transcribe_input_accepts_content_type_parameters(
    client, fake_transcriber
):
    response = _post_audio(client, content_type="audio/webm;codecs=opus")

    assert response.status_code == 200, response.text
    assert fake_transcriber.calls[0]["content_type"] == "audio/webm"


def test_transcribe_input_rejects_bad_content_type(client, fake_transcriber):
    response = _post_audio(client, content_type="text/plain")

    assert response.status_code == 415
    assert "word or phrase" in response.json()["detail"]
    assert not _CYRILLIC.search(response.text)
    assert fake_transcriber.calls == []


def test_transcribe_input_rejects_empty_body(client, fake_transcriber):
    response = _post_audio(client, data=b"")

    assert response.status_code == 415
    assert fake_transcriber.calls == []


def test_transcribe_input_rejects_oversized_audio(
    client, fake_transcriber, monkeypatch
):
    monkeypatch.setattr(main_module, "TRANSCRIBE_MAX_BYTES", 8)

    response = _post_audio(client, data=b"0123456789abcdef")

    assert response.status_code == 413
    assert "word or phrase" in response.json()["detail"]
    assert fake_transcriber.calls == []


def test_transcribe_input_rejects_empty_transcript(client, fake_transcriber):
    fake_transcriber.transcript = "   "

    response = _post_audio(client)

    assert response.status_code == 422
    assert not _CYRILLIC.search(response.text)


def test_transcribe_input_is_disabled_when_model_is_unset(
    client, settings, fake_transcriber
):
    unconfigured = OpenAITranscriber(replace(settings, transcribe_model=""))
    app.dependency_overrides[get_transcriber] = lambda: unconfigured

    response = _post_audio(client)

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Voice input is not configured. Type the word or phrase instead."
    )
    assert not _CYRILLIC.search(response.text)
    assert fake_transcriber.calls == []


def test_transcribe_input_provider_error_is_503_without_leaking(
    client, settings, fake_transcriber
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="SECRET provider detail and key")

    failing = OpenAITranscriber(
        settings,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    app.dependency_overrides[get_transcriber] = lambda: failing

    response = _post_audio(client)

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Voice input is not available right now. Type it instead."
    )
    assert "SECRET" not in response.text
    assert "provider detail" not in response.text
    assert not _CYRILLIC.search(response.text)
