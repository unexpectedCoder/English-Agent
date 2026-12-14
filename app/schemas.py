"""Pydantic request/response schemas for the public API.

These mirror the ORM models but keep the API contract explicit, notably
turning the JSON-backed ``examples``/``tags`` columns into real lists.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models import (
    AttemptOutcome,
    DrillStatus,
    LearningItemType,
    LearningStage,
    LearningStatus,
    TargetUsageMode,
)


class LearningItemCreate(BaseModel):
    """Payload for creating a new learning item."""

    item_type: LearningItemType

    stage: LearningStage = LearningStage.guided

    value: str = Field(
        min_length=1,
        max_length=500,
        examples=["to be at odds with"],
    )

    definition_en: str | None = None
    explanation_en: str | None = None
    pattern: str | None = None

    examples: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)

    source: str = Field(default="manual", max_length=100)
    source_note: str | None = None


class LearningItemUpdate(BaseModel):
    """Payload for partially updating a learning item.

    Only fields that are provided are applied; omitted fields are left
    unchanged.
    """

    value: str | None = Field(default=None, min_length=1, max_length=500)
    definition_en: str | None = None
    explanation_en: str | None = None
    pattern: str | None = None
    examples: list[str] | None = None
    tags: list[str] | None = None
    source: str | None = Field(default=None, max_length=100)
    source_note: str | None = None
    stage: LearningStage | None = None
    status: LearningStatus | None = None


class LearningItemRead(BaseModel):
    """Full representation of a learning item returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    item_type: LearningItemType
    value: str

    definition_en: str | None
    explanation_en: str | None
    pattern: str | None

    examples: list[str]
    tags: list[str]

    source: str
    source_note: str | None

    status: LearningStatus
    stage: LearningStage
    strength: float
    successful_uses: int
    failed_uses: int
    last_error: str | None

    next_review_at: datetime
    last_reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AttemptCreate(BaseModel):
    """Payload for recording a review attempt against an item."""

    exercise_type: str = Field(default="manual", max_length=100)
    response_text: str | None = None

    outcome: AttemptOutcome

    used_target: bool | None = None
    correct: bool | None = None
    appropriate: bool | None = None

    feedback_en: str | None = None
    error_note: str | None = None


class AttemptRead(BaseModel):
    """Representation of a single recorded review attempt."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    item_id: int
    exercise_type: str
    response_text: str | None

    outcome: AttemptOutcome

    used_target: bool | None
    correct: bool | None
    appropriate: bool | None

    feedback_en: str | None
    error_note: str | None
    created_at: datetime


class TodayResponse(BaseModel):
    """The daily review queue: items that are currently due."""

    generated_at: datetime
    total_due: int
    items: list[LearningItemRead]


class DrillCreate(BaseModel):
    """Payload for requesting a drill."""

    item_id: int | None = None
    exercise_type: Literal[
        "auto", "answer_with_target", "transform_sentence"
    ] = "auto"
    target_usage_mode: Literal["auto", "prompted", "spontaneous"] = "auto"
    reuse_existing: bool = True


class DrillTargetRead(BaseModel):
    """Compact target-item summary embedded in a drill."""

    id: int
    item_type: LearningItemType
    value: str
    definition_en: str | None


class DrillTargetUsageRead(BaseModel):
    """How the target was used, including the mode the server enforced."""

    used: bool
    correct: bool
    appropriate: bool
    mode: TargetUsageMode


class DrillGrammarErrorRead(BaseModel):
    """One grammar correction shown to the learner."""

    original: str
    correction: str
    explanation_en: str
    priority: str


class DrillVocabularyFeedbackRead(BaseModel):
    """One vocabulary suggestion shown to the learner."""

    original: str
    suggestion: str
    priority: str


class DrillEvaluationRead(BaseModel):
    """Learner-facing result of evaluating one response."""

    overall_outcome: AttemptOutcome
    target_usage: DrillTargetUsageRead
    grammar_errors: list[DrillGrammarErrorRead]
    vocabulary_feedback: list[DrillVocabularyFeedbackRead]
    feedback_to_user: str
    not_assessable_reason: str | None


class DrillRead(BaseModel):
    """A drill as shown before or after the learner responds.

    While the drill is unanswered no evaluation is included and no model
    answer is ever stored or returned.
    """

    id: int
    status: DrillStatus
    exercise_type: str

    prompt_en: str | None
    instructions_en: str | None

    target_item_id: int
    target_item: DrillTargetRead
    target_usage_mode: TargetUsageMode

    response_text: str | None
    evaluation: DrillEvaluationRead | None
    attempt_id: int | None

    error_note: str | None

    created_at: datetime
    answered_at: datetime | None
    evaluated_at: datetime | None
    expires_at: datetime | None


class DrillResponseCreate(BaseModel):
    """Payload for submitting a learner's text answer."""

    response_text: str = Field(min_length=1, max_length=4000)


class DrillResultRead(BaseModel):
    """Evaluation outcome plus the resulting attempt and item state."""

    drill: DrillRead
    evaluation: DrillEvaluationRead
    attempt: AttemptRead
    item: LearningItemRead


class TranscriptRead(BaseModel):
    """English transcript returned for a recorded answer.

    The client inserts this into the answer box; it is never auto-submitted
    and never persisted by the transcription endpoint itself.
    """

    transcript: str


class QuickItemCreate(BaseModel):
    """Free-form intake: a word or phrase, optionally with context.

    The learner may speak or type the whole thing in one go, for example
    "on the whole - I heard it in a meeting". The server asks the model to
    extract the item and its context, so no manual classification is needed.
    """

    text: str = Field(min_length=1, max_length=2000)


class SpeechCreate(BaseModel):
    """Short English text to speak back to the learner."""

    text: str = Field(min_length=1, max_length=1200)


class WeeklyPeriodRead(BaseModel):
    """Half-open UTC window covered by a weekly report."""

    start: datetime
    end: datetime
    timezone: str = "UTC"


class WeeklyAttemptCountsRead(BaseModel):
    """Attempt totals for the week, broken down by outcome."""

    total: int
    success: int
    partial_success: int
    failure: int
    not_assessable: int


class WeeklyErrorPatternRead(BaseModel):
    """A repeated correction, counted across the week's attempts."""

    original: str
    correction: str
    count: int


class WeeklyAttentionItemRead(BaseModel):
    """A learning item that needs attention based on recent history."""

    item_id: int
    value: str
    stage: LearningStage
    failures_in_window: int
    failed_uses: int
    last_error: str | None


class WeeklyItemActivityRead(BaseModel):
    """Attempt breakdown for one item reviewed during the week."""

    item_id: int
    value: str
    stage: LearningStage
    attempts: int
    success: int
    partial_success: int
    failure: int
    not_assessable: int


class WeeklyTrendPointRead(BaseModel):
    """One completed week inside the trailing four-week trend."""

    period_start: datetime
    attempts: int
    success_rate: float | None
    items_reviewed: int


class WeeklyDueForecastRead(BaseModel):
    """Non-archived items scheduled to fall due in the following week."""

    total: int
    by_stage: dict[str, int]


class WeeklyReportRead(BaseModel):
    """Deterministic, read-only summary of one week of practice.

    ``success_rate`` is successes divided by assessable attempts
    (success + partial_success + failure). ``not_assessable`` attempts are
    excluded from the denominator; when there are none the rate is ``null``.
    ``trend`` lists four completed weeks ending at the reported week, oldest
    first. ``due_forecast`` only counts items, it never changes scheduling.
    """

    period: WeeklyPeriodRead
    attempts: WeeklyAttemptCountsRead
    success_rate: float | None
    items_reviewed: int
    items_by_stage: dict[str, int]
    item_activity: list[WeeklyItemActivityRead]
    trend: list[WeeklyTrendPointRead]
    due_forecast: WeeklyDueForecastRead
    error_patterns: list[WeeklyErrorPatternRead]
    items_needing_attention: list[WeeklyAttentionItemRead]
    message: str
