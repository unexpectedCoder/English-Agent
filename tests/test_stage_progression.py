"""Deterministic learning-stage progression."""

import pytest

from app.models import AttemptOutcome, LearningStage
from app.services import STAGE_ADVANCE_SUCCESSES, update_item_after_attempt
from tests.factories import make_item


def _success(item):
    update_item_after_attempt(
        item=item,
        outcome=AttemptOutcome.success,
        used_target=True,
        correct=True,
        appropriate=True,
        error_note=None,
    )


def _failure(item):
    update_item_after_attempt(
        item=item,
        outcome=AttemptOutcome.failure,
        used_target=False,
        correct=False,
        appropriate=False,
        error_note=None,
    )


def _partial(item):
    update_item_after_attempt(
        item=item,
        outcome=AttemptOutcome.partial_success,
        used_target=True,
        correct=False,
        appropriate=True,
        error_note=None,
    )


def _not_assessable(item):
    update_item_after_attempt(
        item=item,
        outcome=AttemptOutcome.not_assessable,
        used_target=None,
        correct=None,
        appropriate=None,
        error_note=None,
    )


def test_new_items_start_at_guided():
    assert make_item().stage == LearningStage.guided


def test_successes_advance_one_stage_and_reset_progress():
    item = make_item(stage=LearningStage.guided, stage_successes=0)

    _success(item)
    assert item.stage == LearningStage.guided
    assert item.stage_successes == 1

    _success(item)
    assert item.stage == LearningStage.spontaneous
    assert item.stage_successes == 0


def test_spontaneous_successes_reach_delayed():
    item = make_item(
        stage=LearningStage.spontaneous,
        stage_successes=STAGE_ADVANCE_SUCCESSES - 1,
    )

    _success(item)

    assert item.stage == LearningStage.delayed
    assert item.stage_successes == 0


def test_advancement_caps_at_delayed():
    item = make_item(
        stage=LearningStage.delayed,
        stage_successes=STAGE_ADVANCE_SUCCESSES - 1,
    )

    _success(item)

    assert item.stage == LearningStage.delayed
    assert item.stage_successes == 0


@pytest.mark.parametrize(
    ("stage", "expected"),
    [
        (LearningStage.delayed, LearningStage.spontaneous),
        (LearningStage.spontaneous, LearningStage.guided),
        (LearningStage.guided, LearningStage.guided),
    ],
)
def test_failure_steps_back_but_not_below_guided(stage, expected):
    item = make_item(stage=stage, stage_successes=1)

    _failure(item)

    assert item.stage == expected
    assert item.stage_successes == 0


def test_partial_success_keeps_stage_progress():
    item = make_item(stage=LearningStage.guided, stage_successes=1)

    _partial(item)

    assert item.stage == LearningStage.guided
    assert item.stage_successes == 1


def test_not_assessable_keeps_stage_progress():
    item = make_item(stage=LearningStage.guided, stage_successes=1)

    _not_assessable(item)

    assert item.stage == LearningStage.guided
    assert item.stage_successes == 1
