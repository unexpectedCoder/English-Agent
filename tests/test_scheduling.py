"""Review scheduling behaviour."""

from datetime import timedelta

import pytest

from app.models import AttemptOutcome, LearningStage, LearningStatus
from app.services import (
    calculate_next_review,
    update_item_after_attempt,
    utc_now,
)
from tests.factories import make_item


def _days(delta: timedelta) -> float:
    return delta.total_seconds() / 86400


@pytest.mark.parametrize(
    ("outcome", "expected_days"),
    [
        (AttemptOutcome.failure, 1),
        (AttemptOutcome.partial_success, 3),
        (AttemptOutcome.success, 7),
        (AttemptOutcome.not_assessable, 1),
    ],
)
def test_next_review_by_outcome(outcome, expected_days):
    item = make_item()
    review_at = calculate_next_review(item, outcome, None, None, None)
    assert abs(_days(review_at - utc_now()) - expected_days) < 0.01


@pytest.mark.parametrize(
    ("stage", "expected_days"),
    [
        (LearningStage.guided, 7),
        (LearningStage.spontaneous, 10),
        (LearningStage.delayed, 21),
    ],
)
def test_success_interval_depends_on_stage(stage, expected_days):
    item = make_item(stage=stage)
    review_at = calculate_next_review(
        item, AttemptOutcome.success, True, True, True
    )
    assert abs(_days(review_at - utc_now()) - expected_days) < 0.01


def test_advancement_does_not_lengthen_the_immediate_interval():
    item = make_item(stage=LearningStage.guided, stage_successes=1)

    update_item_after_attempt(
        item=item,
        outcome=AttemptOutcome.success,
        used_target=True,
        correct=True,
        appropriate=True,
        error_note=None,
    )

    assert item.stage == LearningStage.spontaneous
    assert abs(_days(item.next_review_at - utc_now()) - 7) < 0.01


def test_weak_success_keeps_seven_day_interval():
    item = make_item(successful_uses=1)
    review_at = calculate_next_review(
        item, AttemptOutcome.success, True, True, True
    )
    assert abs(_days(review_at - utc_now()) - 7) < 0.01


def test_success_updates_strength_and_status():
    item = make_item()
    update_item_after_attempt(
        item=item,
        outcome=AttemptOutcome.success,
        used_target=True,
        correct=True,
        appropriate=True,
        error_note=None,
    )
    assert item.successful_uses == 1
    assert item.failed_uses == 0
    assert item.strength == pytest.approx(0.18)
    assert item.status == LearningStatus.learning
    assert item.last_reviewed_at is not None
    assert abs(_days(item.next_review_at - utc_now()) - 7) < 0.01


def test_failure_records_error_and_reduces_strength():
    item = make_item(strength=0.4)
    update_item_after_attempt(
        item=item,
        outcome=AttemptOutcome.failure,
        used_target=False,
        correct=False,
        appropriate=False,
        error_note="If I would have → If I had",
    )
    assert item.failed_uses == 1
    assert item.strength == pytest.approx(0.25)
    assert item.last_error == "If I would have → If I had"
    assert abs(_days(item.next_review_at - utc_now()) - 1) < 0.01


def test_not_assessable_does_not_penalise_counters():
    item = make_item(strength=0.5)
    update_item_after_attempt(
        item=item,
        outcome=AttemptOutcome.not_assessable,
        used_target=None,
        correct=None,
        appropriate=None,
        error_note=None,
    )
    assert item.successful_uses == 0
    assert item.failed_uses == 0
    assert item.strength == pytest.approx(0.5)
    assert abs(_days(item.next_review_at - utc_now()) - 1) < 0.01


def test_archived_item_stays_archived():
    item = make_item(status=LearningStatus.archived)
    update_item_after_attempt(
        item=item,
        outcome=AttemptOutcome.success,
        used_target=True,
        correct=True,
        appropriate=True,
        error_note=None,
    )
    assert item.status == LearningStatus.archived
