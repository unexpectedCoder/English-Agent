"""Pydantic contracts for JSON returned by the language model.

These types are runtime contracts, not API responses: they validate what
the provider produced before anything is persisted or shown to the learner.
Learner-facing string fields reject Cyrillic so the English-only rule is
enforced for generated content.
"""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models import AttemptOutcome

_CYRILLIC = re.compile(r"[\u0400-\u04FF]")
_PRIORITY_RANK = {"high": 0, "medium": 1, "low": 2}
Priority = Literal["high", "medium", "low"]


class StrictModel(BaseModel):
    """Base for model output: no unknown keys, trimmed strings."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class GeneratedDrillPayload(StrictModel):
    """A single drill as produced by the generator prompt."""

    exercise_type: Literal["answer_with_target"]
    prompt_en: str = Field(min_length=5, max_length=400)
    instructions_en: str = Field(min_length=5, max_length=400)

    @field_validator("prompt_en", "instructions_en")
    @classmethod
    def reject_cyrillic(cls, value: str) -> str:
        if _CYRILLIC.search(value):
            raise ValueError("Learner-facing text must be written in English only.")
        return value


class TargetUsage(StrictModel):
    """How the target item was handled in the learner response."""

    used: bool
    correct: bool
    appropriate: bool


class GrammarError(StrictModel):
    original: str = Field(min_length=1, max_length=300)
    correction: str = Field(min_length=1, max_length=300)
    explanation_en: str = Field(min_length=1, max_length=400)
    priority: Priority = "medium"

    @field_validator("explanation_en")
    @classmethod
    def reject_cyrillic(cls, value: str) -> str:
        if _CYRILLIC.search(value):
            raise ValueError("Learner-facing explanations must be in English only.")
        return value


class VocabularyFeedback(StrictModel):
    original: str = Field(min_length=1, max_length=300)
    suggestion: str = Field(min_length=1, max_length=300)
    priority: Priority = "low"


class EvaluationPayload(StrictModel):
    """Structured assessment of one learner response."""

    overall_outcome: AttemptOutcome
    target_usage: TargetUsage
    grammar_errors: list[GrammarError] = Field(default_factory=list)
    vocabulary_feedback: list[VocabularyFeedback] = Field(default_factory=list)
    feedback_to_user: str = Field(min_length=1, max_length=600)
    not_assessable_reason: str | None = Field(default=None, max_length=300)

    @field_validator("feedback_to_user")
    @classmethod
    def reject_cyrillic(cls, value: str) -> str:
        if _CYRILLIC.search(value):
            raise ValueError("Learner-facing feedback must be in English only.")
        return value

    @field_validator("not_assessable_reason")
    @classmethod
    def reject_cyrillic_reason(cls, value: str | None) -> str | None:
        if value and _CYRILLIC.search(value):
            raise ValueError("The reason shown to the learner must be in English.")
        return value

    @model_validator(mode="after")
    def normalize(self) -> "EvaluationPayload":
        if not self.target_usage.used:
            self.target_usage.correct = False
            self.target_usage.appropriate = False

        if self.overall_outcome == AttemptOutcome.not_assessable:
            if not (self.not_assessable_reason or "").strip():
                raise ValueError(
                    "not_assessable_reason is required when overall_outcome "
                    "is not_assessable"
                )
        else:
            self.not_assessable_reason = None
        return self


def limit_corrections(
    payload: EvaluationPayload,
    max_total: int = 2,
) -> EvaluationPayload:
    """Keep at most ``max_total`` suggestions, highest priority first.

    Deterministic guard for the "no more than two corrections" rule; a model
    that returns more should not cost the learner an extra retry round.
    """
    total = len(payload.grammar_errors) + len(payload.vocabulary_feedback)
    if total <= max_total:
        return payload

    entries = [
        (_PRIORITY_RANK[error.priority], 0, index, error)
        for index, error in enumerate(payload.grammar_errors)
    ] + [
        (_PRIORITY_RANK[feedback.priority], 1, index, feedback)
        for index, feedback in enumerate(payload.vocabulary_feedback)
    ]
    entries.sort(key=lambda entry: (entry[0], entry[1], entry[2]))
    kept = entries[:max_total]

    grammar_errors = [entry[3] for entry in kept if entry[1] == 0]
    vocabulary_feedback = [entry[3] for entry in kept if entry[1] == 1]

    return payload.model_copy(
        update={
            "grammar_errors": grammar_errors,
            "vocabulary_feedback": vocabulary_feedback,
        }
    )
