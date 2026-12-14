"""Scheduling and strength update logic for learning items.

Kept free of FastAPI/HTTP concerns so the review heuristic can be tested
and replaced independently of the API layer.

Stage progression is deliberately deterministic: two successes at the
current stage advance one step, a failure steps back one stage (never below
``guided``), and partial or unassessable answers leave progress unchanged.
"""

from datetime import UTC, datetime, timedelta

from app.models import (
    AttemptOutcome,
    LearningItem,
    LearningStage,
    LearningStatus,
    TargetUsageMode,
)

# Successes at the current stage needed to advance one step.
STAGE_ADVANCE_SUCCESSES = 2

# Full ladder, weakest to strongest. New items start at ``guided``.
_STAGE_LADDER = (
    LearningStage.recognition,
    LearningStage.controlled,
    LearningStage.guided,
    LearningStage.spontaneous,
    LearningStage.delayed,
)

# Failures never push an item below guided: the product is production-first.
_FAILURE_FLOOR = LearningStage.guided

# Success intervals by stage. Delayed reuse waits three weeks.
_SUCCESS_INTERVAL_DAYS = {
    LearningStage.recognition: 7,
    LearningStage.controlled: 7,
    LearningStage.guided: 7,
    LearningStage.spontaneous: 10,
    LearningStage.delayed: 21,
}
_DEFAULT_SUCCESS_DAYS = 7


def utc_now() -> datetime:
    """Return the current time as an aware UTC datetime."""
    return datetime.now(UTC)


def current_stage(item: LearningItem) -> LearningStage:
    """Return the item's stage, defaulting to ``guided`` when unset."""
    stage = getattr(item, "stage", None)
    return stage if isinstance(stage, LearningStage) else LearningStage.guided


def calculate_next_review(
    item: LearningItem,
    outcome: AttemptOutcome,
    used_target: bool | None,
    correct: bool | None,
    appropriate: bool | None,
    *,
    stage: LearningStage | None = None,
) -> datetime:
    """Return when the item should next be reviewed.

    The interval depends on the outcome and, for successes, on the stage the
    attempt was made at. ``stage`` lets callers schedule against the stage
    before any advancement triggered by the same attempt, so advancing does
    not immediately lengthen the gap for the new, harder stage.
    """
    now = utc_now()

    if outcome in (AttemptOutcome.not_assessable, AttemptOutcome.failure):
        return now + timedelta(days=1)

    if outcome == AttemptOutcome.partial_success:
        return now + timedelta(days=3)

    review_stage = stage or current_stage(item)
    return now + timedelta(
        days=_SUCCESS_INTERVAL_DAYS.get(review_stage, _DEFAULT_SUCCESS_DAYS)
    )


def update_item_after_attempt(
    item: LearningItem,
    outcome: AttemptOutcome,
    used_target: bool | None,
    correct: bool | None,
    appropriate: bool | None,
    error_note: str | None,
) -> None:
    """Mutate ``item`` in response to a completed review attempt.

    Updates the success/failure counters and ``strength``, advances the
    stage ladder, records the latest error note, updates the lifecycle
    status, and reschedules the next review. The caller is responsible for
    committing the session.
    """
    now = utc_now()
    stage_at_attempt = current_stage(item)

    if outcome == AttemptOutcome.success:
        item.successful_uses += 1
        item.strength = min(1.0, item.strength + 0.18)

    elif outcome == AttemptOutcome.partial_success:
        item.successful_uses += 1
        item.strength = min(1.0, item.strength + 0.06)

    elif outcome == AttemptOutcome.failure:
        item.failed_uses += 1
        item.strength = max(0.0, item.strength - 0.15)

    if error_note:
        item.last_error = error_note

    _advance_stage(item, outcome)

    if item.status != LearningStatus.archived:
        if item.successful_uses >= 5 and item.strength >= 0.8:
            item.status = LearningStatus.maintained
        else:
            item.status = LearningStatus.learning

    item.last_reviewed_at = now
    item.next_review_at = calculate_next_review(
        item=item,
        outcome=outcome,
        used_target=used_target,
        correct=correct,
        appropriate=appropriate,
        stage=stage_at_attempt,
    )


def _advance_stage(item: LearningItem, outcome: AttemptOutcome) -> None:
    """Move the item along the ladder based on the latest attempt."""
    stage = current_stage(item)
    successes = item.stage_successes or 0

    if outcome == AttemptOutcome.success:
        successes += 1
        if successes >= STAGE_ADVANCE_SUCCESSES:
            stage = _step(stage, +1)
            successes = 0
    elif outcome == AttemptOutcome.failure:
        stage = _step(stage, -1)
        successes = 0
    # partial_success and not_assessable leave stage progress unchanged.

    item.stage = stage
    item.stage_successes = successes


def _step(stage: LearningStage, direction: int) -> LearningStage:
    """Move one rung up (+1) or down (-1), respecting the failure floor."""
    index = _STAGE_LADDER.index(stage)
    floor = _STAGE_LADDER.index(_FAILURE_FLOOR)

    if direction < 0:
        if index <= floor:
            return stage
        return _STAGE_LADDER[index - 1]

    return _STAGE_LADDER[min(index + 1, len(_STAGE_LADDER) - 1)]


def resolve_outcome(
    *,
    mode: TargetUsageMode,
    used_target: bool,
    correct: bool | None,
    appropriate: bool | None,
    llm_outcome: AttemptOutcome,
) -> AttemptOutcome:
    """Derive the scheduling outcome from target usage, not the model's claim.

    Keeping this deterministic in code preserves the distinction between
    prompted drills (ignoring a direct instruction counts as a failure) and
    spontaneous drills (not using the target simply makes the response
    unsuitable for assessment, without penalising the item).
    """
    if llm_outcome == AttemptOutcome.not_assessable:
        return AttemptOutcome.not_assessable

    if not used_target:
        if mode == TargetUsageMode.spontaneous:
            return AttemptOutcome.not_assessable
        return AttemptOutcome.failure

    if correct is True and appropriate is True:
        return AttemptOutcome.success

    return AttemptOutcome.partial_success
