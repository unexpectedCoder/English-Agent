"""Text-to-speech provider interface and an OpenAI-compatible client.

Speech output mirrors voice input: a short English reply can be spoken back to
the learner. When ``TTS_MODEL`` is unset the endpoint reports that speech
output is not configured and the learner UI falls back to the browser's
built-in voice, so the feature degrades instead of breaking.

The provider is any OpenAI-compatible ``/audio/speech`` endpoint. The text is
sent to whichever provider is configured, so a self-hosted server keeps it on
your own hardware. Never log the text or the provider response body.
"""

from typing import Protocol

import httpx

from app.config import Settings

SPEECH_CONTENT_TYPE = "audio/mpeg"

NOT_CONFIGURED_DETAIL = (
    "Speech output is not configured. The reply is shown as text."
)
UNAVAILABLE_DETAIL = (
    "Speech output is not available right now. The reply is shown as text."
)


class SpeechError(RuntimeError):
    """Any provider-side failure; surfaced as a generic English 503."""


class SpeechConfigError(SpeechError):
    """Speech output is not configured; surfaced as a distinct English 503."""


class SpeechSynthesizer(Protocol):
    """Minimal interface a text-to-speech provider must satisfy."""

    def synthesize(self, *, text: str) -> bytes:
        """Return encoded audio for ``text``; never persist it."""
        ...


class OpenAISpeechSynthesizer:
    """``SpeechSynthesizer`` for any OpenAI-compatible speech endpoint."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self._http_client = http_client or httpx.Client()

    def synthesize(self, *, text: str) -> bytes:
        """Return MP3 audio for ``text``.

        Raises ``SpeechConfigError`` if unconfigured and ``SpeechError`` on
        any provider failure.
        """
        self._require_config()

        url = f"{self._base_url().rstrip('/')}/audio/speech"
        headers = {"Content-Type": "application/json"}
        if self._settings.llm_api_key:
            headers["Authorization"] = (
                f"Bearer {self._settings.llm_api_key}"
            )

        payload = {
            "model": self._settings.tts_model,
            "input": text,
            "voice": self._settings.tts_voice,
            "response_format": "mp3",
        }
        # Playback speed is applied by the learner UI from the
        # X-Speech-Speed response header. Providers commonly ignore or reject
        # the `speed` field, so it is deliberately not sent here.

        try:
            response = self._http_client.post(
                url,
                headers=headers,
                json=payload,
                timeout=self._timeout_seconds(),
            )
        except httpx.TimeoutException as exc:
            raise SpeechError(UNAVAILABLE_DETAIL) from exc
        except httpx.HTTPError as exc:
            raise SpeechError(UNAVAILABLE_DETAIL) from exc

        if response.status_code >= 400:
            # Do not include the provider reply: it can contain keys or
            # internal routing details. The UI falls back to the browser voice.
            raise SpeechError(UNAVAILABLE_DETAIL)

        audio = response.content
        if not audio:
            raise SpeechError(UNAVAILABLE_DETAIL)
        return audio

    def _require_config(self) -> None:
        """Raise ``SpeechConfigError`` unless a model and URL are set."""
        if not self._settings.tts_model or not self._base_url():
            raise SpeechConfigError(NOT_CONFIGURED_DETAIL)

    def _base_url(self) -> str:
        """Return the TTS base URL, falling back to the LLM base URL."""
        base_url = self._settings.tts_base_url or self._settings.llm_base_url
        if not base_url.strip():
            raise SpeechConfigError(NOT_CONFIGURED_DETAIL)
        return base_url

    def _timeout_seconds(self) -> float:
        """Return the TTS timeout, falling back to the LLM timeout."""
        if self._settings.tts_timeout_seconds is not None:
            return self._settings.tts_timeout_seconds
        return self._settings.llm_timeout_seconds
