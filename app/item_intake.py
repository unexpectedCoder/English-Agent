"""Prepare a learning item from the learner's free-form word/phrase input.

The learner says or types the item, optionally with context. One model call
extracts the item verbatim, classifies it and writes a short learner-facing
definition. Nothing is persisted here: the endpoint creates the row only after
this succeeds, so a model failure never leaves a half-prepared item behind.

The verbatim check is deliberate. A model that silently "corrects" or
paraphrases the learner's wording would store something the learner never
wrote, so such output is rejected and repaired before anything is saved.
"""

from dataclasses import dataclass

from app.config import Settings
from app.drill_service import SUPPORTED_TARGET_TYPES
from app.llm.prompts import (
    PROMPT_VERSION_QUICK_ITEM,
    QUICK_ITEM_TEMPERATURE,
    build_quick_item_prompt,
)
from app.llm.protocol import LLMClient, LLMConfigError, LLMError
from app.llm.runner import call_llm_json
from app.llm.schemas import QuickItemPayload
from app.models import LearningItemType

NOT_ENGLISH_DETAIL = (
    "That does not look like an English word or phrase I can prepare. "
    "Check the spelling and try again."
)
UNAVAILABLE_DETAIL = (
    "I could not prepare that item right now. Try again in a moment."
)

_SUPPORTED_VALUES = {
    item_type.value for item_type in SUPPORTED_TARGET_TYPES
}

# Normalise typographic punctuation before the substring check so a curly
# apostrophe returned by the model still matches the learner's input.
_PUNCTUATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
    }
)


class ItemNotEnglishError(Exception):
    """The input is not a usable English item; surfaced as HTTP 422."""

    def __init__(self, detail: str = NOT_ENGLISH_DETAIL) -> None:
        super().__init__(detail)
        self.detail = detail


class ItemIntakeError(Exception):
    """The model could not prepare the item; surfaced as HTTP 503."""

    def __init__(self, detail: str = UNAVAILABLE_DETAIL) -> None:
        super().__init__(detail)
        self.detail = detail


@dataclass(frozen=True)
class PreparedItem:
    """Validated fields ready to be stored as a ``LearningItem``."""

    value: str
    context: str | None
    item_type: LearningItemType
    definition_en: str
    explanation_en: str | None


def _normalize(text: str) -> str:
    return " ".join(text.translate(_PUNCTUATION).split()).casefold()


def _strip_outer_quotes(text: str) -> str:
    """Remove quotes the model may have wrapped around the item."""
    value = text.strip()
    changed = True
    while changed and len(value) >= 2:
        changed = False
        for quote in ("'", '"', "`"):
            if value.startswith(quote) and value.endswith(quote):
                value = value[1:-1].strip()
                changed = True
    return value


def _check_payload(
    payload: QuickItemPayload,
    learner_input: str,
) -> list[str]:
    """Semantic checks that Pydantic cannot express on its own."""
    if not payload.valid:
        return []

    problems: list[str] = []
    value = _strip_outer_quotes(payload.value or "")
    if not value:
        problems.append("value must not be empty")
    elif _normalize(value) not in _normalize(learner_input):
        problems.append(
            "value must be copied verbatim from the learner's input; "
            "do not translate, correct or paraphrase it"
        )

    if payload.item_type not in _SUPPORTED_VALUES:
        problems.append("item_type is not a supported drill target")

    if not (payload.definition_en or "").strip():
        problems.append("definition_en must not be empty")

    return problems


def prepare_item(
    *,
    llm: LLMClient,
    settings: Settings,
    text: str,
) -> PreparedItem:
    """Ask the model to turn ``text`` into a validated item.

    ``LLMConfigError`` propagates so the existing 503 handler can report the
    missing configuration. Every other model failure becomes
    ``ItemIntakeError``; a rejected input becomes ``ItemNotEnglishError``.
    """
    system, user = build_quick_item_prompt(text)

    try:
        result = call_llm_json(
            client=llm,
            schema=QuickItemPayload,
            system=system,
            user=user,
            max_attempts=settings.llm_max_attempts,
            backoff_seconds=settings.llm_retry_backoff_seconds,
            temperature=QUICK_ITEM_TEMPERATURE,
            prompt_version=PROMPT_VERSION_QUICK_ITEM,
            semantic_check=lambda payload: _check_payload(payload, text),
        )
    except LLMConfigError:
        raise
    except LLMError as exc:
        raise ItemIntakeError() from exc

    payload = result.payload
    if not payload.valid:
        raise ItemNotEnglishError()

    # The semantic check already rejected unknown values; the Literal on the
    # schema rejects them earlier, so this cannot raise in practice.
    item_type = LearningItemType(payload.item_type)

    return PreparedItem(
        value=_strip_outer_quotes(payload.value or ""),
        context=(payload.context or "").strip() or None,
        item_type=item_type,
        definition_en=(payload.definition_en or "").strip(),
        explanation_en=(payload.explanation_en or "").strip() or None,
    )
