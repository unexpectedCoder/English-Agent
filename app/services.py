"""Scheduling and strength update logic for learning items.

Kept free of FastAPI/HTTP concerns so the review heuristic can be tested
and replaced independently of the API layer.
"""

from datetime import UTC, datetime, timedelta

from app.models import (
    AttemptOutcome,
    LearningItem,
    LearningStatus,
    TargetUsageMode,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def calculate_next_review(
    item: LearningItem,
    outcome: AttemptOutcome,
    used_target: bool | None,
    correct: bool | None,
    appropriate: bool | None,
) -> datetime:
    """
    MVP review heuristic.

    This is intentionally simple and should be replaceable later
    with a more evidence-based scheduler.
    """
    now = utc_now()

    if outcome == AttemptOutcome.not_assessable:
        return now + timedelta(days=1)

    if outcome == AttemptOutcome.failure:
        return now + timedelta(days=1)

    if outcome == AttemptOutcome.partial_success:
        return now + timedelta(days=3)

    # outcome == success
    spontaneous_success = (
        used_target is True and correct is True and appropriate is True
    )

    if spontaneous_success and item.successful_uses >= 3:
        return now + timedelta(days=21)

    return now + timedelta(days=7)


def update_item_after_attempt(
    item: LearningItem,
    outcome: AttemptOutcome,
    used_target: bool | None,
    correct: bool | None,
    appropriate: bool | None,
    error_note: str | None,
) -> None:
    """Mutate ``item`` in response to a completed review attempt.

    Updates the success/failure counters and ``strength``, records the
    latest error note, advances the item's status, and reschedules the
    next review. The caller is responsible for committing the session.
    """
    now = utc_now()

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

    if item.successful_uses >= 5 and item.strength >= 0.8:
        item.status = LearningStatus.maintained
    elif item.status != LearningStatus.archived:
        item.status = LearningStatus.learning

    item.last_reviewed_at = now
    item.next_review_at = calculate_next_review(
        item=item,
        outcome=outcome,
        used_target=used_target,
        correct=correct,
        appropriate=appropriate,
    )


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
