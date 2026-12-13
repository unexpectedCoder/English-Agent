"""Deterministic outcome resolution for prompted and spontaneous drills."""

import pytest

from app.models import AttemptOutcome, TargetUsageMode
from app.services import resolve_outcome

PROMPTED = TargetUsageMode.prompted
SPONTANEOUS = TargetUsageMode.spontaneous


@pytest.mark.parametrize(
    ("mode", "used", "correct", "appropriate", "llm_outcome", "expected"),
    [
        # Prompted: the learner was told to use the target.
        (PROMPTED, False, False, False, AttemptOutcome.failure, AttemptOutcome.failure),
        (PROMPTED, True, True, True, AttemptOutcome.success, AttemptOutcome.success),
        (PROMPTED, True, False, True, AttemptOutcome.partial_success, AttemptOutcome.partial_success),
        (PROMPTED, True, True, False, AttemptOutcome.partial_success, AttemptOutcome.partial_success),
        # Spontaneous: absence of the target is not a failure.
        (SPONTANEOUS, False, False, False, AttemptOutcome.partial_success, AttemptOutcome.not_assessable),
        (SPONTANEOUS, True, True, True, AttemptOutcome.success, AttemptOutcome.success),
        (SPONTANEOUS, True, False, True, AttemptOutcome.partial_success, AttemptOutcome.partial_success),
    ],
)
def test_resolve_outcome(mode, used, correct, appropriate, llm_outcome, expected):
    assert (
        resolve_outcome(
            mode=mode,
            used_target=used,
            correct=correct,
            appropriate=appropriate,
            llm_outcome=llm_outcome,
        )
        == expected
    )


def test_not_assessable_always_wins():
    assert (
        resolve_outcome(
            mode=PROMPTED,
            used_target=True,
            correct=True,
            appropriate=True,
            llm_outcome=AttemptOutcome.not_assessable,
        )
        == AttemptOutcome.not_assessable
    )
