"""Voice input: the transcription endpoint, limits, and graceful failures.

Microphone capture, MediaRecorder and offline voice cannot be exercised with
Starlette's ``TestClient``; those need manual verification on a device over
HTTPS (or localhost). These tests cover the server contract only and stay
fully offline by overriding the transcriber dependency.
"""

import re
from dataclasses import replace

import httpx

import app.main as main_module
from app.llm.transcription import (
    NOT_CONFIGURED_DETAIL,
    UNAVAILABLE_DETAIL,
    OpenAITranscriber,
)
from app.main import app, get_transcriber
from tests.factories import create_item, generate_drill

_CYRILLIC = re.compile(r"[\u0400-\u04FF]")

AUDIO = b"\x1aE\xdf\xa3fake-webm-audio"
TRANSCRIPT = "I think working from home has clear benefits."


def _post_audio(client, drill_id, data=AUDIO, content_type="audio/webm"):
    return client.post(
        f"/drills/{drill_id}/transcribe",
        content=data,
        headers={"Content-Type": content_type},
    )


def _drill(client, fake_llm):
    create_item(client)
    return generate_drill(client, fake_llm)


def test_transcribe_returns_fake_transcript(client, fake_llm, fake_transcriber):
    drill = _drill(client, fake_llm)
    fake_transcriber.transcript = TRANSCRIPT

    response = _post_audio(client, drill["id"], content_type="audio/webm")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transcript"] == TRANSCRIPT
    assert not _CYRILLIC.search(response.text)

    assert len(fake_transcriber.calls) == 1
    call = fake_transcriber.calls[0]
    assert call["content_type"] == "audio/webm"
    assert call["filename"] == "answer.webm"
    assert call["audio_size"] == len(AUDIO)


def test_transcribe_accepts_content_type_parameters(
    client, fake_llm, fake_transcriber
):
    drill = _drill(client, fake_llm)

    response = _post_audio(
        client, drill["id"], content_type="audio/webm;codecs=opus"
    )

    assert response.status_code == 200, response.text
    assert fake_transcriber.calls[0]["content_type"] == "audio/webm"


def test_transcribe_is_disabled_when_model_is_unset(
    client, fake_llm, fake_transcriber, settings
):
    drill = _drill(client, fake_llm)
    unconfigured = OpenAITranscriber(replace(settings, transcribe_model=""))
    app.dependency_overrides[get_transcriber] = lambda: unconfigured

    response = _post_audio(client, drill["id"])

    assert response.status_code == 503
    assert response.json()["detail"] == NOT_CONFIGURED_DETAIL
    assert not _CYRILLIC.search(response.text)
    assert fake_transcriber.calls == []


def test_provider_error_is_503_without_leaking_provider_body(
    client, fake_llm, fake_transcriber, settings
):
    drill = _drill(client, fake_llm)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="SECRET provider detail and key")

    failing = OpenAITranscriber(
        settings,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    app.dependency_overrides[get_transcriber] = lambda: failing

    response = _post_audio(client, drill["id"])

    assert response.status_code == 503
    assert response.json()["detail"] == UNAVAILABLE_DETAIL
    assert "SECRET" not in response.text
    assert "provider detail" not in response.text
    assert not _CYRILLIC.search(response.text)


def test_oversized_audio_is_rejected(client, fake_llm, fake_transcriber, monkeypatch):
    drill = _drill(client, fake_llm)
    monkeypatch.setattr(main_module, "TRANSCRIBE_MAX_BYTES", 8)

    response = _post_audio(client, drill["id"], data=b"0123456789abcdef")

    assert response.status_code == 413
    assert not _CYRILLIC.search(response.text)
    assert fake_transcriber.calls == []


def test_bad_content_type_is_rejected(client, fake_llm, fake_transcriber):
    drill = _drill(client, fake_llm)

    response = _post_audio(client, drill["id"], content_type="text/plain")

    assert response.status_code == 415
    assert not _CYRILLIC.search(response.text)
    assert fake_transcriber.calls == []


def test_empty_body_is_rejected(client, fake_llm, fake_transcriber):
    drill = _drill(client, fake_llm)

    response = _post_audio(client, drill["id"], data=b"")

    assert response.status_code == 415
    assert fake_transcriber.calls == []


def test_empty_transcript_is_unprocessable(client, fake_llm, fake_transcriber):
    drill = _drill(client, fake_llm)
    fake_transcriber.transcript = "   "

    response = _post_audio(client, drill["id"])

    assert response.status_code == 422
    assert not _CYRILLIC.search(response.text)


def test_unknown_drill_is_404(client, fake_transcriber):
    response = _post_audio(client, 999999)

    assert response.status_code == 404
    assert not _CYRILLIC.search(response.text)
    assert fake_transcriber.calls == []


def test_cancelled_drill_is_409(client, fake_llm, fake_transcriber):
    drill = _drill(client, fake_llm)
    assert client.post(f"/drills/{drill['id']}/cancel").status_code == 200

    response = _post_audio(client, drill["id"])

    assert response.status_code == 409
    assert not _CYRILLIC.search(response.text)
    assert fake_transcriber.calls == []


def test_transcription_does_not_persist_audio_or_change_the_drill(
    client, fake_llm, fake_transcriber
):
    item = create_item(client)
    drill = generate_drill(client, fake_llm)

    response = _post_audio(client, drill["id"])
    assert response.status_code == 200, response.text

    stored = client.get(f"/drills/{drill['id']}").json()
    assert stored["status"] == "generated"
    assert stored["response_text"] is None

    attempts = client.get(f"/items/{item['id']}/attempts").json()
    assert attempts == []

    # The fake records only metadata, never the audio bytes themselves.
    assert "audio" not in fake_transcriber.calls[0]
