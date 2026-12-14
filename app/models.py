"""SQLAlchemy ORM models for learning items and their review attempts.

The domain separates what is being learned (``LearningItem``) from each
individual review practice (``Attempt``), so that scheduling and strength
can be derived from a history of attempts.
"""

import enum
from datetime import UTC, datetime

from sqlalchemy import DateTime, Enum, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utc_now() -> datetime:
    """Return the current time as an aware UTC datetime."""
    return datetime.now(UTC)


class LearningItemType(str, enum.Enum):
    """The kind of language knowledge a ``LearningItem`` represents."""

    word = "word"
    expression = "expression"
    collocation = "collocation"
    idiom = "idiom"
    phrasal_verb = "phrasal_verb"
    grammar = "grammar"
    pronunciation = "pronunciation"
    personal_error = "personal_error"
    topic = "topic"


class LearningStatus(str, enum.Enum):
    """Lifecycle stage of a learning item in the review system."""

    new = "new"
    learning = "learning"
    maintained = "maintained"
    archived = "archived"


class LearningStage(str, enum.Enum):
    """Progression stage in the production-focused learning ladder.

    The product works on stages three to five; new items start at
    ``guided`` so the learner produces language from the first drill.
    """

    recognition = "recognition"
    controlled = "controlled"
    guided = "guided"
    spontaneous = "spontaneous"
    delayed = "delayed"


class AttemptOutcome(str, enum.Enum):
    """How well the learner performed during a single practice attempt."""

    success = "success"
    partial_success = "partial_success"
    failure = "failure"
    not_assessable = "not_assessable"


class DrillStatus(str, enum.Enum):
    """Lifecycle state of a generated exercise."""

    generated = "generated"
    answered = "answered"
    evaluated = "evaluated"
    expired = "expired"
    cancelled = "cancelled"
    failed = "failed"


class TargetUsageMode(str, enum.Enum):
    """Whether the drill explicitly asks for the target or only invites it."""

    prompted = "prompted"
    spontaneous = "spontaneous"


class LearningItem(Base):
    """A single word, phrase, or grammar point the user is learning.

    Tracks spaced-repetition state (``strength``, success/failure counts,
    and ``next_review_at``) plus the content shown when reviewing it.
    ``examples`` and ``tags`` are stored as JSON strings in the database.
    """

    __tablename__ = "learning_items"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    item_type: Mapped[LearningItemType] = mapped_column(
        Enum(LearningItemType),
        nullable=False,
        index=True,
    )

    value: Mapped[str] = mapped_column(String(500), nullable=False, index=True)
    definition_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    explanation_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    pattern: Mapped[str | None] = mapped_column(Text, nullable=True)

    examples_json: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="[]",
    )
    tags_json: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="[]",
    )

    source: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="manual",
    )
    source_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[LearningStatus] = mapped_column(
        Enum(LearningStatus),
        nullable=False,
        default=LearningStatus.new,
        index=True,
    )

    stage: Mapped[LearningStage] = mapped_column(
        Enum(LearningStage),
        nullable=False,
        default=LearningStage.guided,
    )
    stage_successes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    strength: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        default=0.0,
    )

    successful_uses: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )
    failed_uses: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    next_review_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        index=True,
    )
    last_reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )

    attempts: Mapped[list["Attempt"]] = relationship(
        back_populates="item",
        cascade="all, delete-orphan",
    )
    drills: Mapped[list["Drill"]] = relationship(
        back_populates="item",
        cascade="all, delete-orphan",
    )


class Attempt(Base):
    """A record of one review attempt made against a ``LearningItem``.

    Attempts are append-only history: each one captures the learner's
    response and assessment, while the parent item holds the aggregate
    scheduling state.
    """

    __tablename__ = "attempts"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    item_id: Mapped[int] = mapped_column(
        ForeignKey("learning_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    exercise_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="manual",
    )

    response_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    outcome: Mapped[AttemptOutcome] = mapped_column(
        Enum(AttemptOutcome),
        nullable=False,
    )

    used_target: Mapped[bool | None] = mapped_column(nullable=True)
    correct: Mapped[bool | None] = mapped_column(nullable=True)
    appropriate: Mapped[bool | None] = mapped_column(nullable=True)

    feedback_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )

    item: Mapped[LearningItem] = relationship(back_populates="attempts")


class Drill(Base):
    """One LLM-generated exercise targeting a single learning item.

    A drill moves through ``generated`` -> ``answered`` -> ``evaluated``.
    Unanswered drills expire lazily. Generation failures are kept as
    ``failed`` rows (with null prompts) so broken model output remains
    debuggable. JSON-backed diagnostics live in text columns, matching the
    existing ``examples_json``/``tags_json`` convention.
    """

    __tablename__ = "drills"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    status: Mapped[DrillStatus] = mapped_column(
        Enum(DrillStatus),
        nullable=False,
        default=DrillStatus.generated,
        index=True,
    )

    exercise_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        default="answer_with_target",
    )

    # Nullable only for failed generation rows, where the model never
    # produced a usable prompt.
    prompt_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    instructions_en: Mapped[str | None] = mapped_column(Text, nullable=True)

    target_item_id: Mapped[int] = mapped_column(
        ForeignKey("learning_items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_usage_mode: Mapped[TargetUsageMode] = mapped_column(
        Enum(TargetUsageMode),
        nullable=False,
        default=TargetUsageMode.prompted,
    )

    llm_context_json: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="{}",
    )
    llm_raw_output: Mapped[str | None] = mapped_column(Text, nullable=True)

    response_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    evaluation_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    evaluation_raw_output: Mapped[str | None] = mapped_column(Text, nullable=True)

    error_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    attempt_id: Mapped[int | None] = mapped_column(
        ForeignKey("attempts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )
    answered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    evaluated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )

    item: Mapped[LearningItem] = relationship(back_populates="drills")
