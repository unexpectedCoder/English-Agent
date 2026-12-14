"""HTTP client for any OpenAI-compatible ``/chat/completions`` endpoint.

Works with OpenAI, OpenRouter, LM Studio, llama.cpp server and Ollama's
``/v1`` endpoint. Kept intentionally thin: the provider envelope is
translated into ``LLMCompletion`` or the shared exception types, and the
response body is returned untouched for the validation layer.
"""

import json
import time
from typing import Any

import httpx

from app.config import Settings
from app.llm.protocol import (
    LLMCompletion,
    LLMConfigError,
    LLMOutputError,
    LLMTransportError,
)

_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
_MAX_STORED_BODY = 4000


class OpenAICompatibleClient:
    """``LLMClient`` implementation for the OpenAI chat completions API."""

    def __init__(
        self,
        settings: Settings,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings
        self._http_client = http_client or httpx.Client()

    def complete_json(
        self,
        *,
        system: str,
        user: str,
        temperature: float | None = None,
    ) -> LLMCompletion:
        """Call ``/chat/completions`` and return the raw assistant text.

        Raises ``LLMTransportError`` for retryable failures,
        ``LLMConfigError`` for missing config or rejected requests, and
        ``LLMOutputError`` for unusable response envelopes.
        """
        self._require_config()

        url = f"{self._settings.llm_base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self._settings.llm_api_key:
            headers["Authorization"] = f"Bearer {self._settings.llm_api_key}"

        payload: dict[str, Any] = {
            "model": self._settings.llm_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if self._settings.llm_json_mode:
            payload["response_format"] = {"type": "json_object"}

        resolved_temperature = self._resolve_temperature(temperature)
        if resolved_temperature is not None:
            payload["temperature"] = resolved_temperature

        started = time.monotonic()
        try:
            response = self._http_client.post(
                url,
                json=payload,
                headers=headers,
                timeout=self._settings.llm_timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            raise LLMTransportError("The LLM provider timed out.") from exc
        except httpx.HTTPError as exc:
            raise LLMTransportError(
                f"The LLM provider could not be reached ({exc.__class__.__name__})."
            ) from exc

        duration_ms = int((time.monotonic() - started) * 1000)
        body = response.text[:_MAX_STORED_BODY]

        if response.status_code in _RETRYABLE_STATUS:
            raise LLMTransportError(
                f"The LLM provider returned HTTP {response.status_code}: {body}"
            )

        if response.status_code >= 400:
            # The body is omitted: it is returned to the client and can
            # contain provider internals.
            raise LLMConfigError(
                f"The LLM provider rejected the request with "
                f"HTTP {response.status_code}. Check the LLM settings."
            )

        try:
            data = response.json()
            text = data["choices"][0]["message"]["content"]
            model = data.get("model") or self._settings.llm_model
            usage = data.get("usage") or {}
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise LLMOutputError(
                "The LLM provider returned an unexpected response envelope.",
                raw_output=body,
            ) from exc

        if not isinstance(text, str) or not text.strip():
            raise LLMOutputError(
                "The LLM provider returned an empty completion.",
                raw_output=body,
            )

        return LLMCompletion(
            text=text,
            model=model,
            duration_ms=duration_ms,
            usage=usage if isinstance(usage, dict) else {},
        )

    def _resolve_temperature(self, requested: float | None) -> float | None:
        """Apply the ``LLM_TEMPERATURE`` policy to a per-call value."""
        mode = self._settings.llm_temperature_mode
        if mode == "off":
            return None
        if mode == "fixed":
            return self._settings.llm_temperature_value
        return requested

    def _require_config(self) -> None:
        """Raise ``LLMConfigError`` when the base URL or model is unset."""
        missing = [
            name
            for name, value in (
                ("LLM_BASE_URL", self._settings.llm_base_url),
                ("LLM_MODEL", self._settings.llm_model),
            )
            if not value
        ]
        if missing:
            raise LLMConfigError(
                "The LLM provider is not configured. Missing: "
                + ", ".join(missing)
            )
