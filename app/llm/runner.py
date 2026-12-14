"""Validate LLM output and repair it with a small bounded retry loop.

The loop is deliberately provider-agnostic: it asks the same client again
with the previous output and the validation problems appended to the
conversation, which converges much faster than full regeneration.
"""

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError

from app.llm.protocol import (
    LLMClient,
    LLMCompletion,
    LLMOutputError,
    LLMTransportError,
)

ModelT = TypeVar("ModelT", bound=BaseModel)

_FENCED_BLOCK = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)
_MAX_REPAIR_OUTPUT = 2000


@dataclass(frozen=True)
class StructuredResult(Generic[ModelT]):
    """A validated payload plus metadata useful for debugging."""

    payload: ModelT
    raw_output: str
    model: str
    attempts: int
    duration_ms: int
    problems: list[str] = field(default_factory=list)

    def metadata(self, **extra: Any) -> dict[str, Any]:
        """Return a JSON-serialisable diagnostics dict, plus ``extra``."""
        data: dict[str, Any] = {
            "model": self.model,
            "attempts": self.attempts,
            "duration_ms": self.duration_ms,
            "problems": self.problems,
        }
        data.update(extra)
        return data


def extract_json_object(text: str) -> str:
    """Return the JSON object contained in ``text``.

    Handles models that wrap JSON in a fenced block or add surrounding prose.
    Raises ``ValueError`` when no object can be found.
    """
    fenced = _FENCED_BLOCK.search(text)
    candidate = fenced.group(1) if fenced else text

    start = candidate.find("{")
    end = candidate.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("No JSON object found in the model output.")
    return candidate[start : end + 1]


def _format_validation_error(exc: Exception) -> str:
    """Summarise up to five validation problems as one line."""
    if isinstance(exc, ValidationError):
        problems = []
        for error in exc.errors()[:5]:
            location = ".".join(str(part) for part in error.get("loc", ()))
            problems.append(f"{location}: {error.get('msg', 'invalid value')}")
        return "; ".join(problems)
    return str(exc)


def _repair_message(problems: list[str], raw_output: str | None) -> str:
    """Build the text appended to the prompt to request a corrected reply."""
    previous = (raw_output or "")[:_MAX_REPAIR_OUTPUT]
    return (
        "\n\n---\n"
        "Your previous output was rejected.\n"
        "Problems:\n"
        + "\n".join(f"- {problem}" for problem in problems)
        + "\n\nPrevious output:\n"
        + previous
        + "\n\nReturn only a corrected JSON object that matches the requested "
        "schema. Do not include prose or code fences."
    )


def call_llm_json(
    *,
    client: LLMClient,
    schema: type[ModelT],
    system: str,
    user: str,
    max_attempts: int = 3,
    backoff_seconds: float = 0.5,
    temperature: float | None = None,
    prompt_version: str | None = None,
    semantic_check: Callable[[ModelT], list[str]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> StructuredResult[ModelT]:
    """Ask ``client`` for JSON matching ``schema``, repairing invalid output.

    Retries cover transport failures and validation failures, up to
    ``max_attempts`` total calls. Non-retryable provider errors propagate
    immediately. On exhaustion ``LLMOutputError`` carries the last raw
    output and every problem encountered.
    """
    current_user = user
    problems_history: list[str] = []
    last_raw: str | None = None
    last_model: str | None = None
    total_ms = 0
    last_transport_error: LLMTransportError | None = None

    for attempt in range(1, max_attempts + 1):
        if attempt > 1:
            sleep(backoff_seconds * (attempt - 1))

        try:
            completion: LLMCompletion = client.complete_json(
                system=system,
                user=current_user,
                temperature=temperature,
            )
        except LLMTransportError as exc:
            last_transport_error = exc
            problems_history.append(f"attempt {attempt}: {exc}")
            continue
        except LLMOutputError as exc:
            if exc.raw_output:
                last_raw = exc.raw_output
            problems_history.append(f"attempt {attempt}: {exc}")
            continue

        last_raw = completion.text
        last_model = completion.model
        total_ms += completion.duration_ms

        problems: list[str] = []
        payload: ModelT | None = None
        try:
            payload = schema.model_validate_json(extract_json_object(completion.text))
        except (ValueError, ValidationError) as exc:
            problems = [f"attempt {attempt}: {_format_validation_error(exc)}"]
        else:
            if semantic_check is not None:
                semantic_problems = semantic_check(payload)
                if semantic_problems:
                    problems = [f"attempt {attempt}: {p}" for p in semantic_problems]

        if not problems and payload is not None:
            return StructuredResult(
                payload=payload,
                raw_output=completion.text,
                model=completion.model,
                attempts=attempt,
                duration_ms=total_ms,
                problems=problems_history,
            )

        problems_history.extend(problems)
        current_user = user + _repair_message(problems, completion.text)

    metadata = {
        "prompt_version": prompt_version,
        "attempts": max_attempts,
        "duration_ms": total_ms,
        "model": last_model,
    }
    message = "The language model did not return usable JSON."
    if last_transport_error is not None and last_raw is None:
        message = f"The language model was unreachable: {last_transport_error}"
    raise LLMOutputError(
        message,
        raw_output=last_raw,
        problems=problems_history,
        attempts=max_attempts,
        metadata=metadata,
    )
