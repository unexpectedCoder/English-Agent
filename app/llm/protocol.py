"""Provider-agnostic LLM interface and error hierarchy.

Endpoint and service code depend only on ``LLMClient``. A concrete provider
(see ``app.llm.openai_compat``) translates HTTP details into these errors,
and ``app.llm.runner`` turns raw text into validated Pydantic models.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class LLMCompletion:
    """One raw completion returned by a provider."""

    text: str
    model: str
    duration_ms: int
    usage: dict[str, Any] = field(default_factory=dict)


class LLMError(RuntimeError):
    """Base class for all LLM integration failures."""


class LLMConfigError(LLMError):
    """Provider configuration is missing or the provider rejected it."""


class LLMTransportError(LLMError):
    """The provider was unreachable or returned a retryable HTTP error."""


class LLMOutputError(LLMError):
    """The provider replied, but not with usable structured JSON.

    Carries the last raw output and the validation problems so callers can
    persist diagnostics instead of losing them.
    """

    def __init__(
        self,
        message: str,
        *,
        raw_output: str | None = None,
        problems: list[str] | None = None,
        attempts: int = 0,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.raw_output = raw_output
        self.problems = problems or []
        self.attempts = attempts
        self.metadata = metadata or {}


class LLMClient(Protocol):
    """Minimal interface every provider implementation must satisfy."""

    def complete_json(
        self,
        *,
        system: str,
        user: str,
        temperature: float | None = None,
    ) -> LLMCompletion:
        """Return raw assistant text; never parse domain JSON here."""
        ...
