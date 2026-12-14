"""Speech-to-text provider interface and an OpenAI-compatible client.

Voice input is deliberately kept separate from drill evaluation: this layer
only turns a short audio clip into English text. The learner then reviews and
submits that text through the normal response endpoint, so transcription
mistakes never silently become assessment mistakes.

The provider is any OpenAI-compatible ``/audio/transcriptions`` endpoint, which
means a cloud API or a self-hosted Whisper server can be used without changing
application code (point ``TRANSCRIBE_BASE_URL`` at either). Audio is sent to
whichever provider is configured, so a self-hosted server keeps it on your own
hardware. Never log the audio or the provider response body.
"""

from typing import Protocol

import httpx

from app.config import Settings

NOT_CONFIGURED_DETAIL = "Voice input is not configured. Type your answer instead."
UNAVAILABLE_DETAIL = (
    "Voice input is not available right now. Type your answer instead."
)

_EXTENSION_BY_TYPE = {
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "m4a",
    "audio/m4a": "m4a",
    "audio/x-m4a": "m4a",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
}


class TranscriptionError(RuntimeError):
    """Any provider-side failure; surfaced as a generic English 503."""


class TranscriptionConfigError(TranscriptionError):
    """Voice input is not configured; surfaced as a distinct English 503."""


def filename_for(content_type: str) -> str:
    """Return a benign filename for the multipart part; never user supplied."""
    extension = _EXTENSION_BY_TYPE.get(content_type, "webm")
    return f"answer.{extension}"


class Transcriber(Protocol):
    """Minimal interface a speech-to-text provider must satisfy."""

    def transcribe(
        self,
        *,
        audio: bytes,
        filename: str,
        content_type: str,
    ) -> str:
        """Transcribe one clip to English text; never persist the audio."""
        ...


class OpenAITranscriber:
    """``Transcriber`` for any OpenAI-compatible transcription endpoint."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self._http_client = http_client or httpx.Client()

    def transcribe(
        self,
        *,
        audio: bytes,
        filename: str,
        content_type: str,
    ) -> str:
        """Return the transcript (possibly empty) for one audio clip.

        Raises ``TranscriptionConfigError`` if unconfigured and
        ``TranscriptionError`` on any provider failure.
        """
        self._require_config()

        url = f"{self._base_url().rstrip('/')}/audio/transcriptions"
        headers: dict[str, str] = {}
        if self._settings.llm_api_key:
            headers["Authorization"] = (
                f"Bearer {self._settings.llm_api_key}"
            )

        files = {"file": (filename, audio, content_type)}
        data = {"model": self._settings.transcribe_model}

        try:
            response = self._http_client.post(
                url,
                headers=headers,
                files=files,
                data=data,
                timeout=self._timeout_seconds(),
            )
        except httpx.TimeoutException as exc:
            raise TranscriptionError(UNAVAILABLE_DETAIL) from exc
        except httpx.HTTPError as exc:
            raise TranscriptionError(UNAVAILABLE_DETAIL) from exc

        if response.status_code >= 400:
            # Do not include the provider reply: it can contain keys or
            # internal routing details. The UI only needs the English notice.
            raise TranscriptionError(UNAVAILABLE_DETAIL)

        try:
            payload = response.json()
            text = payload["text"]
        except (ValueError, KeyError, TypeError) as exc:
            raise TranscriptionError(UNAVAILABLE_DETAIL) from exc

        if not isinstance(text, str):
            raise TranscriptionError(UNAVAILABLE_DETAIL)

        # An empty string is a valid envelope but means nothing was heard;
        # the endpoint turns that into 422 so the learner can retry or type.
        return text

    def _require_config(self) -> None:
        """Raise ``TranscriptionConfigError`` unless a model and URL are set."""
        if not self._settings.transcribe_model or not self._base_url():
            raise TranscriptionConfigError(NOT_CONFIGURED_DETAIL)

    def _base_url(self) -> str:
        """Return the transcription base URL, falling back to the LLM one."""
        base_url = (
            self._settings.transcribe_base_url or self._settings.llm_base_url
        )
        if not base_url.strip():
            raise TranscriptionConfigError(NOT_CONFIGURED_DETAIL)
        return base_url

    def _timeout_seconds(self) -> float:
        """Return the transcription timeout, falling back to the LLM one."""
        if self._settings.transcribe_timeout_seconds is not None:
            return self._settings.transcribe_timeout_seconds
        return self._settings.llm_timeout_seconds
