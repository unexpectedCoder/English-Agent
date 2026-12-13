"""Pydantic request/response schemas for the public API.

These mirror the ORM models but keep the API contract explicit, notably
turning the JSON-backed ``examples``/``tags`` columns into real lists.
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models import AttemptOutcome, LearningItemType, LearningStatus


class LearningItemCreate(BaseModel):
    """Payload for creating a new learning item."""

    item_type: LearningItemType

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
