"""Drill use cases: selection, generation, evaluation and lifecycle.

No FastAPI imports here. The service raises small domain errors carrying an
HTTP status, which the endpoints translate. The review scheduler is reused
unchanged, so drills feed the same Attempt history as manual practice.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.llm.prompts import (
    EVALUATION_TEMPERATURE,
    GENERATION_TEMPERATURE,
    PROMPT_VERSION_EVALUATION,
    PROMPT_VERSION_GENERATION,
    build_evaluation_prompt,
    build_generation_prompt,
)
from app.llm.protocol import LLMClient, LLMConfigError, LLMError
from app.llm.runner import call_llm_json
from app.llm.schemas import (
    EvaluationPayload,
    GeneratedDrillPayload,
    limit_corrections,
)
from app.models import (
    Attempt,
    AttemptOutcome,
    Drill,
    DrillStatus,
    LearningItem,
    LearningItemType,
    LearningStage,
    LearningStatus,
    TargetUsageMode,
)
from app.services import (
    current_stage,
    resolve_outcome,
    update_item_after_attempt,
)

EXERCISE_ANSWER_WITH_TARGET = "answer_with_target"
EXERCISE_TRANSFORM_SENTENCE = "transform_sentence"
SUPPORTED_EXERCISE_TYPES = (
    EXERCISE_ANSWER_WITH_TARGET,
    EXERCISE_TRANSFORM_SENTENCE,
)

# Text production drills make no sense for these item types yet.
SUPPORTED_TARGET_TYPES = (
    LearningItemType.word,
    LearningItemType.expression,
    LearningItemType.collocation,
    LearningItemType.idiom,
    LearningItemType.phrasal_verb,
    LearningItemType.grammar,
    LearningItemType.personal_error,
)

_MAX_STORED_TEXT = 4000
_MAX_ERROR_NOTE = 1000
_MAX_REUSED_PROMPTS = 3


class DrillError(Exception):
    """Base class for drill use-case failures with an HTTP status."""

    status_code = 400

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class DrillNotFoundError(DrillError):
    """The drill or target item does not exist (HTTP 404)."""

    status_code = 404


class UnsupportedTargetError(DrillError):
    """The requested item type, exercise or mode is unsupported (HTTP 422)."""

    status_code = 422


class DrillStateError(DrillError):
    """The drill is in a state that forbids the action (HTTP 409)."""

    status_code = 409


class ResponseTooShortError(DrillError):
    """The answer has too few words to assess (HTTP 422)."""

    status_code = 422


@dataclass(frozen=True)
class GenerationResult:
    """A drill plus whether an existing one was reused."""

    drill: Drill
    reused: bool


def utc_now() -> datetime:
    """Return the current time as an aware UTC datetime."""
    return datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    """Attach UTC to datetimes read back from SQLite (which drops tzinfo)."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def effective_status(drill: Drill) -> DrillStatus:
    """Return the status the learner should see.

    Expiry is computed on read so no background job is required; write paths
    persist the transition.
    """
    if (
        drill.status == DrillStatus.generated
        and drill.expires_at is not None
        and _as_utc(drill.expires_at) <= utc_now()
    ):
        return DrillStatus.expired
    return drill.status


def select_target_item(db: Session, item_id: int | None) -> LearningItem:
    """Resolve an explicit item or take the next due one from the queue."""
    if item_id is not None:
        item = db.get(LearningItem, item_id)
        if item is None or item.status == LearningStatus.archived:
            raise DrillNotFoundError("Learning item not found.")
        if item.item_type not in SUPPORTED_TARGET_TYPES:
            raise UnsupportedTargetError(
                f"Text drills are not supported for item type "
                f"'{item.item_type.value}' yet."
            )
        return item

    now = utc_now()
    statement = (
        select(LearningItem)
        .where(
            LearningItem.status != LearningStatus.archived,
            LearningItem.next_review_at <= now,
            LearningItem.item_type.in_(SUPPORTED_TARGET_TYPES),
        )
        .order_by(
            LearningItem.next_review_at.asc(),
            LearningItem.strength.asc(),
            LearningItem.created_at.asc(),
        )
        .limit(1)
    )
    item = db.scalars(statement).first()
    if item is None:
        raise DrillNotFoundError("No items are due for review.")
    return item


def generate_drill(
    *,
    db: Session,
    llm: LLMClient,
    settings: Settings,
    item_id: int | None = None,
    exercise_type: str = "auto",
    target_usage_mode: str | TargetUsageMode = "auto",
    reuse_existing: bool = True,
) -> GenerationResult:
    """Select an item and generate (or reuse) one drill for it."""
    item = select_target_item(db, item_id)
    stage = current_stage(item)
    resolved_type = _resolve_exercise_type(exercise_type, stage)

    raw_mode = (
        target_usage_mode.value
        if isinstance(target_usage_mode, TargetUsageMode)
        else target_usage_mode
    )
    if (
        resolved_type == EXERCISE_TRANSFORM_SENTENCE
        and raw_mode == "spontaneous"
    ):
        raise UnsupportedTargetError(
            "Controlled transformation drills are only available in "
            "prompted mode."
        )

    mode = _resolve_usage_mode(target_usage_mode, stage)
    if resolved_type == EXERCISE_TRANSFORM_SENTENCE:
        mode = TargetUsageMode.prompted

    if reuse_existing:
        existing = _find_reusable_drill(
            db,
            item=item,
            exercise_type=resolved_type,
            target_usage_mode=mode,
        )
        if existing is not None:
            return GenerationResult(drill=existing, reused=True)

    recent_prompts = _recent_prompts(db, item.id)
    system, user = build_generation_prompt(
        item=item,
        exercise_type=resolved_type,
        target_usage_mode=mode.value,
        recent_prompts=recent_prompts,
        learning_stage=stage.value,
    )

    try:
        result = call_llm_json(
            client=llm,
            schema=GeneratedDrillPayload,
            system=system,
            user=user,
            max_attempts=settings.llm_max_attempts,
            backoff_seconds=settings.llm_retry_backoff_seconds,
            temperature=GENERATION_TEMPERATURE,
            prompt_version=PROMPT_VERSION_GENERATION,
            semantic_check=lambda payload: check_generated_drill(
                payload, item, mode, resolved_type
            ),
        )
    except LLMConfigError:
        raise
    except LLMError as exc:
        _persist_failed_generation(
            db,
            item=item,
            exercise_type=resolved_type,
            target_usage_mode=mode,
            settings=settings,
            exc=exc,
        )
        raise

    payload: GeneratedDrillPayload = result.payload
    now = utc_now()

    drill = Drill(
        status=DrillStatus.generated,
        exercise_type=payload.exercise_type,
        prompt_en=payload.prompt_en,
        instructions_en=payload.instructions_en,
        target_item_id=item.id,
        target_usage_mode=mode,
        llm_context_json=json.dumps(
            {
                "provider": "openai_compatible",
                "stage": "generation",
                "learning_stage": stage.value,
                **result.metadata(prompt_version=PROMPT_VERSION_GENERATION),
                "generator_temperature": GENERATION_TEMPERATURE,
                "recent_prompts": recent_prompts,
                "recorded_at": now.isoformat(),
            }
        ),
        llm_raw_output=_truncate(result.raw_output),
        expires_at=now + timedelta(hours=settings.drill_ttl_hours),
    )

    db.add(drill)
    db.commit()
    db.refresh(drill)
    return GenerationResult(drill=drill, reused=False)


def submit_response(
    *,
    db: Session,
    llm: LLMClient,
    settings: Settings,
    drill: Drill,
    response_text: str,
) -> Drill:
    """Record a learner answer, evaluate it, and schedule the next review.

    Submission is allowed from ``generated`` and from ``answered`` without an
    evaluation, which makes a failed evaluation retryable without losing the
    learner's text.
    """
    status = effective_status(drill)
    if status == DrillStatus.expired:
        drill.status = DrillStatus.expired
        db.commit()
        raise DrillStateError("This drill has expired. Request a new drill.")
    if status == DrillStatus.failed:
        raise DrillStateError(
            "This drill was not generated successfully. Request a new drill."
        )
    if status == DrillStatus.cancelled:
        raise DrillStateError("This drill was cancelled.")
    if status == DrillStatus.evaluated:
        raise DrillStateError("This drill has already been evaluated.")

    text = response_text.strip()
    word_count = len(
        [
            token
            for token in re.split(r"\s+", text)
            if re.search(r"[A-Za-z0-9]", token)
        ]
    )
    if word_count < settings.drill_min_response_words:
        raise ResponseTooShortError(
            "The response is too short to assess. Please write at least "
            f"{settings.drill_min_response_words} words."
        )

    drill.response_text = text
    drill.status = DrillStatus.answered
    drill.answered_at = utc_now()
    drill.error_note = None
    db.commit()

    item = drill.item
    system, user = build_evaluation_prompt(
        item=item,
        drill=drill,
        response_text=text,
    )

    try:
        result = call_llm_json(
            client=llm,
            schema=EvaluationPayload,
            system=system,
            user=user,
            max_attempts=settings.llm_max_attempts,
            backoff_seconds=settings.llm_retry_backoff_seconds,
            temperature=EVALUATION_TEMPERATURE,
            prompt_version=PROMPT_VERSION_EVALUATION,
        )
    except LLMConfigError:
        raise
    except LLMError as exc:
        drill.error_note = _truncate(f"Evaluation failed: {exc}", _MAX_ERROR_NOTE)
        drill.evaluation_raw_output = _truncate(
            getattr(exc, "raw_output", None)
        )
        _merge_context(
            drill,
            {
                "evaluation_error": {
                    "stage": "evaluation",
                    "error_type": type(exc).__name__,
                    "attempts": getattr(exc, "attempts", None),
                    "problems": getattr(exc, "problems", []),
                    "recorded_at": utc_now().isoformat(),
                }
            },
        )
        db.commit()
        raise

    evaluation = limit_corrections(
        result.payload,
        max_total=2,
    )

    outcome = resolve_outcome(
        mode=drill.target_usage_mode,
        used_target=evaluation.target_usage.used,
        correct=evaluation.target_usage.correct,
        appropriate=evaluation.target_usage.appropriate,
        llm_outcome=evaluation.overall_outcome,
    )
    error_note = (
        None
        if outcome == AttemptOutcome.not_assessable
        else _top_grammar_error(evaluation)
    )

    attempt = Attempt(
        item_id=item.id,
        exercise_type=drill.exercise_type,
        response_text=text,
        outcome=outcome,
        used_target=evaluation.target_usage.used,
        correct=evaluation.target_usage.correct,
        appropriate=evaluation.target_usage.appropriate,
        feedback_en=evaluation.feedback_to_user,
        error_note=error_note,
    )
    update_item_after_attempt(
        item=item,
        outcome=outcome,
        used_target=attempt.used_target,
        correct=attempt.correct,
        appropriate=attempt.appropriate,
        error_note=error_note,
    )

    db.add(attempt)
    db.flush()

    stored_evaluation = evaluation.model_dump(mode="json")
    # Keep the stored evaluation consistent with the server-derived outcome,
    # including spontaneous answers that simply did not use the target.
    stored_evaluation["overall_outcome"] = outcome.value
    if outcome == AttemptOutcome.not_assessable:
        if not stored_evaluation.get("not_assessable_reason"):
            stored_evaluation["not_assessable_reason"] = (
                _default_not_assessable_reason(drill)
            )
    else:
        stored_evaluation["not_assessable_reason"] = None

    drill.evaluation_json = json.dumps(stored_evaluation)
    drill.evaluation_raw_output = _truncate(result.raw_output)
    drill.attempt_id = attempt.id
    drill.status = DrillStatus.evaluated
    drill.evaluated_at = utc_now()
    _merge_context(
        drill,
        {
            "evaluation": result.metadata(
                prompt_version=PROMPT_VERSION_EVALUATION
            )
        },
    )

    db.commit()
    db.refresh(drill)
    return drill


def cancel_drill(*, db: Session, drill: Drill) -> Drill:
    """Cancel an unanswered drill."""
    status = effective_status(drill)
    if status == DrillStatus.expired:
        drill.status = DrillStatus.expired
        db.commit()
        raise DrillStateError("This drill has expired. Request a new drill.")
    if status != DrillStatus.generated:
        raise DrillStateError(
            f"A drill with status '{status.value}' cannot be cancelled."
        )

    drill.status = DrillStatus.cancelled
    db.commit()
    db.refresh(drill)
    return drill


def _resolve_exercise_type(
    requested: str,
    stage: LearningStage,
) -> str:
    """Turn ``auto`` into the exercise implied by the item's stage.

    Lower stages get a scaffolded controlled transformation; the production
    stages keep the open ``answer_with_target`` drill.
    """
    if requested == "auto":
        if stage in (LearningStage.recognition, LearningStage.controlled):
            return EXERCISE_TRANSFORM_SENTENCE
        return EXERCISE_ANSWER_WITH_TARGET
    if requested not in SUPPORTED_EXERCISE_TYPES:
        raise UnsupportedTargetError(
            "exercise_type must be 'auto', 'answer_with_target' or "
            "'transform_sentence'."
        )
    return requested


def _resolve_usage_mode(
    requested: str | TargetUsageMode,
    stage: LearningStage,
) -> TargetUsageMode:
    """Turn ``auto`` into the mode implied by the item's stage."""
    raw = requested.value if isinstance(requested, TargetUsageMode) else requested
    if raw == "auto":
        if stage in (LearningStage.spontaneous, LearningStage.delayed):
            return TargetUsageMode.spontaneous
        return TargetUsageMode.prompted
    try:
        return TargetUsageMode(raw)
    except ValueError as exc:
        raise UnsupportedTargetError(
            "target_usage_mode must be 'auto', 'prompted' or 'spontaneous'."
        ) from exc


def _find_reusable_drill(
    db: Session,
    *,
    item: LearningItem,
    exercise_type: str,
    target_usage_mode: TargetUsageMode,
) -> Drill | None:
    """Return the newest unexpired, unanswered drill matching the request."""
    statement = (
        select(Drill)
        .where(
            Drill.target_item_id == item.id,
            Drill.status == DrillStatus.generated,
            Drill.exercise_type == exercise_type,
            Drill.target_usage_mode == target_usage_mode,
            Drill.expires_at > utc_now(),
        )
        .order_by(Drill.created_at.desc())
        .limit(1)
    )
    return db.scalars(statement).first()


def _recent_prompts(db: Session, item_id: int) -> list[str]:
    """Return the item's latest prompts, oldest first, to avoid repeats."""
    statement = (
        select(Drill.prompt_en)
        .where(
            Drill.target_item_id == item_id,
            Drill.prompt_en.is_not(None),
        )
        .order_by(Drill.created_at.desc())
        .limit(_MAX_REUSED_PROMPTS)
    )
    prompts = [prompt for prompt in db.scalars(statement).all() if prompt]
    return list(reversed(prompts))


_CHECKED_MARKERS = (
    "for example",
    "e.g.",
    "for instance",
    "something like",
    "you can say",
    "you could say",
    "try saying",
)


def check_generated_drill(
    payload: GeneratedDrillPayload,
    item: LearningItem,
    mode: TargetUsageMode = TargetUsageMode.prompted,
    exercise_type: str = EXERCISE_ANSWER_WITH_TARGET,
) -> list[str]:
    """Semantic checks that need the target item, mode and exercise type.

    Prompted drills must quote the target; spontaneous drills must never
    reveal it, otherwise the learner cannot produce it unprompted. A
    controlled transformation must leave the target out of the source
    sentence so the learner has to add it.
    """
    instructions = payload.instructions_en.lower()
    prompt = payload.prompt_en.lower()
    combined = f"{payload.prompt_en}\n{payload.instructions_en}".lower()
    candidates = [item.value]
    if item.pattern:
        candidates.append(item.pattern)

    present = [
        candidate
        for candidate in candidates
        if candidate.strip() and candidate.strip().lower() in combined
    ]
    present_in_prompt = [
        candidate
        for candidate in candidates
        if candidate.strip() and candidate.strip().lower() in prompt
    ]

    problems: list[str] = []

    if payload.exercise_type != exercise_type:
        problems.append(
            f"exercise_type must be '{exercise_type}' for this drill."
        )

    if exercise_type == EXERCISE_TRANSFORM_SENTENCE and present_in_prompt:
        problems.append(
            "For a controlled transformation, prompt_en must not contain "
            f"the target item ('{item.value}'); the learner has to add it."
        )

    if mode == TargetUsageMode.spontaneous:
        if present:
            problems.append(
                "For a spontaneous drill, neither prompt_en nor "
                "instructions_en may mention the target item "
                f"('{item.value}'); the learner must use it without a hint."
            )
    elif not any(
        candidate.strip() and candidate.strip().lower() in instructions
        for candidate in candidates
    ):
        problems.append(
            "instructions_en must explicitly quote the target item "
            f"('{item.value}') so the learner knows what to use."
        )

    marker = next(
        (marker for marker in _CHECKED_MARKERS if marker in combined),
        None,
    )
    if marker is not None:
        problems.append(
            "prompt_en and instructions_en must not contain a sample "
            f"answer or an example hint ('{marker}'). Tell the learner "
            "what to do, but do not show them how to say it."
        )

    return problems


def _persist_failed_generation(
    db: Session,
    *,
    item: LearningItem,
    exercise_type: str,
    target_usage_mode: TargetUsageMode,
    settings: Settings,
    exc: LLMError,
) -> None:
    """Store a ``failed`` drill row so broken model output stays debuggable."""
    context = {
        "provider": "openai_compatible",
        "stage": "generation",
        "learning_stage": current_stage(item).value,
        "model": settings.llm_model,
        "prompt_version": PROMPT_VERSION_GENERATION,
        "error_type": type(exc).__name__,
        "attempts": getattr(exc, "attempts", None),
        "problems": getattr(exc, "problems", []),
        "recorded_at": utc_now().isoformat(),
    }
    drill = Drill(
        status=DrillStatus.failed,
        exercise_type=exercise_type,
        prompt_en=None,
        instructions_en=None,
        target_item_id=item.id,
        target_usage_mode=target_usage_mode,
        llm_context_json=json.dumps(context),
        llm_raw_output=_truncate(getattr(exc, "raw_output", None)),
        error_note=_truncate(str(exc), _MAX_ERROR_NOTE),
        expires_at=None,
    )
    db.add(drill)
    db.commit()
    db.refresh(drill)


def _default_not_assessable_reason(drill: Drill) -> str:
    """Fallback learner-facing reason when the model gave none."""
    if drill.target_usage_mode == TargetUsageMode.spontaneous:
        return "The target did not appear in the answer."
    return "The answer could not be assessed."


def _top_grammar_error(evaluation: EvaluationPayload) -> str | None:
    """Format the highest-priority grammar error as ``original → correction``."""
    if not evaluation.grammar_errors:
        return None
    rank = {"high": 0, "medium": 1, "low": 2}
    best = min(evaluation.grammar_errors, key=lambda error: rank[error.priority])
    return f"{best.original} → {best.correction}"


def _merge_context(drill: Drill, extra: dict) -> None:
    """Merge ``extra`` into the drill's JSON diagnostics column."""
    try:
        data = json.loads(drill.llm_context_json or "{}")
    except json.JSONDecodeError:
        data = {}
    data.update(extra)
    drill.llm_context_json = json.dumps(data)


def _truncate(value: str | None, limit: int = _MAX_STORED_TEXT) -> str | None:
    """Cap stored text at ``limit`` characters, passing ``None`` through."""
    if value is None:
        return None
    return value[:limit]
