"""Weekly report aggregation over Attempt history (offline, no LLM)."""

import json
import re
from datetime import date, datetime, timedelta

from app.models import (
    Attempt,
    AttemptOutcome,
    Drill,
    DrillStatus,
    LearningStage,
    LearningStatus,
    TargetUsageMode,
)
from app.reports import default_week_start, week_bounds
from tests.factories import make_item

CYRILLIC = re.compile(r"[\u0400-\u04FF]")

WEEK = date(2026, 11, 30)  # Monday
START, END = week_bounds(WEEK)


def _add_item(
    db,
    *,
    value="to a certain extent",
    stage=LearningStage.guided,
    failed_uses=0,
    status=LearningStatus.learning,
):
    item = make_item(
        value=value,
        stage=stage,
        failed_uses=failed_uses,
        status=status,
    )
    db.add(item)
    db.flush()
    return item


def _add_attempt(
    db,
    item,
    *,
    outcome=AttemptOutcome.success,
    created_at,
    error_note=None,
):
    attempt = Attempt(
        item_id=item.id,
        exercise_type="answer_with_target",
        response_text="I agree to a certain extent.",
        outcome=outcome,
        used_target=True,
        correct=True,
        appropriate=True,
        feedback_en=None,
        error_note=error_note,
    )
    attempt.created_at = created_at
    db.add(attempt)
    db.flush()
    return attempt


def _add_evaluated_drill(db, item, attempt, grammar_errors):
    evaluation = {
        "overall_outcome": "partial_success",
        "target_usage": {"used": True, "correct": True, "appropriate": True},
        "grammar_errors": grammar_errors,
        "vocabulary_feedback": [],
        "feedback_to_user": "Keep the tense consistent.",
        "not_assessable_reason": None,
    }
    drill = Drill(
        status=DrillStatus.evaluated,
        exercise_type="answer_with_target",
        prompt_en="Do you agree?",
        instructions_en="Answer in two sentences.",
        target_item_id=item.id,
        target_usage_mode=TargetUsageMode.prompted,
        llm_context_json="{}",
        evaluation_json=json.dumps(evaluation),
        attempt_id=attempt.id,
    )
    db.add(drill)
    db.flush()
    return drill


def _grammar(original, correction):
    return {
        "original": original,
        "correction": correction,
        "explanation_en": "Use the correct form here.",
        "priority": "high",
    }


def test_week_boundary_includes_start_excludes_end(client, db):
    item = _add_item(db)
    _add_attempt(db, item, created_at=START - timedelta(seconds=1))
    _add_attempt(db, item, created_at=START)
    _add_attempt(
        db,
        item,
        outcome=AttemptOutcome.partial_success,
        created_at=START + timedelta(days=3),
    )
    _add_attempt(
        db,
        item,
        outcome=AttemptOutcome.failure,
        created_at=START + timedelta(days=6, hours=23),
    )
    _add_attempt(
        db,
        item,
        outcome=AttemptOutcome.not_assessable,
        created_at=END,
    )
    db.commit()

    body = client.get(
        "/reports/weekly", params={"week_start": "2026-11-30"}
    ).json()

    assert body["attempts"] == {
        "total": 3,
        "success": 1,
        "partial_success": 1,
        "failure": 1,
        "not_assessable": 0,
    }
    assert body["period"]["start"].startswith("2026-11-30")
    assert body["period"]["end"].startswith("2026-12-07")


def test_success_rate_excludes_not_assessable(client, db):
    item = _add_item(db)
    _add_attempt(db, item, created_at=START)
    _add_attempt(
        db,
        item,
        outcome=AttemptOutcome.not_assessable,
        created_at=START + timedelta(days=1),
    )
    _add_attempt(
        db,
        item,
        outcome=AttemptOutcome.failure,
        created_at=START + timedelta(days=2),
    )
    db.commit()

    body = client.get("/reports/weekly", params={"week_start": "2026-11-30"}).json()

    # 1 success over 2 assessable attempts; the not_assessable one is excluded.
    assert body["success_rate"] == 0.5


def test_success_rate_is_null_without_assessable_attempts(client, db):
    item = _add_item(db)
    _add_attempt(
        db,
        item,
        outcome=AttemptOutcome.not_assessable,
        created_at=START,
    )
    db.commit()

    body = client.get("/reports/weekly", params={"week_start": "2026-11-30"}).json()

    assert body["success_rate"] is None
    assert body["attempts"]["total"] == 1


def test_items_reviewed_and_stage_breakdown(client, db):
    guided_a = _add_item(db, stage=LearningStage.guided)
    guided_b = _add_item(db, stage=LearningStage.guided)
    spontaneous = _add_item(db, stage=LearningStage.spontaneous)
    delayed = _add_item(db, stage=LearningStage.delayed)
    unreviewed = _add_item(db, stage=LearningStage.guided)

    for index, item in enumerate((guided_a, guided_b, spontaneous, delayed)):
        _add_attempt(
            db,
            item,
            created_at=START + timedelta(hours=index),
        )
    db.commit()

    body = client.get("/reports/weekly", params={"week_start": "2026-11-30"}).json()

    assert body["items_reviewed"] == 4
    assert body["items_by_stage"] == {
        "recognition": 0,
        "controlled": 0,
        "guided": 2,
        "spontaneous": 1,
        "delayed": 1,
    }
    assert unreviewed.id  # created but never reviewed this week


def test_error_patterns_are_normalized_and_ordered(client, db):
    item = _add_item(db)
    first = _add_attempt(db, item, created_at=START)
    _add_evaluated_drill(
        db, item, first, [_grammar("If I would have time", "If I had time")]
    )
    second = _add_attempt(db, item, created_at=START + timedelta(hours=1))
    _add_evaluated_drill(
        db, item, second, [_grammar("if i would have time ", "if i had time")]
    )
    third = _add_attempt(db, item, created_at=START + timedelta(hours=2))
    _add_evaluated_drill(
        db, item, third, [_grammar("I am agree", "I agree")]
    )
    db.commit()

    body = client.get("/reports/weekly", params={"week_start": "2026-11-30"}).json()

    patterns = body["error_patterns"]
    assert len(patterns) == 2
    assert patterns[0]["count"] == 2
    assert patterns[0]["original"] == "If I would have time"
    assert patterns[0]["correction"] == "If I had time"
    assert patterns[1]["original"] == "I am agree"


def test_error_patterns_fall_back_to_error_note(client, db):
    item = _add_item(db)
    _add_attempt(
        db,
        item,
        outcome=AttemptOutcome.partial_success,
        created_at=START,
        error_note="I has went → I have gone",
    )
    # A freeform note without an arrow has no reliable correction.
    _add_attempt(
        db,
        item,
        outcome=AttemptOutcome.partial_success,
        created_at=START + timedelta(hours=1),
        error_note="Some general comment.",
    )
    db.commit()

    body = client.get("/reports/weekly", params={"week_start": "2026-11-30"}).json()

    assert body["error_patterns"] == [
        {
            "original": "I has went",
            "correction": "I have gone",
            "count": 1,
        }
    ]


def test_error_patterns_are_capped(client, db):
    item = _add_item(db)
    for index in range(12):
        attempt = _add_attempt(
            db,
            item,
            created_at=START + timedelta(minutes=index),
        )
        _add_evaluated_drill(
            db,
            item,
            attempt,
            [_grammar(f"wrong {index}", f"right {index}")],
        )
    db.commit()

    body = client.get("/reports/weekly", params={"week_start": "2026-11-30"}).json()

    assert len(body["error_patterns"]) == 10


def test_items_needing_attention(client, db):
    window_failure = _add_item(db, value="to be at odds with", failed_uses=1)
    _add_attempt(
        db,
        window_failure,
        outcome=AttemptOutcome.failure,
        created_at=START,
        error_note="to be at odd with → to be at odds with",
    )

    chronic = _add_item(db, value="by and large", failed_uses=3)

    _add_item(db, value="on the whole", failed_uses=1)  # ignored
    _add_item(
        db,
        value="archived item",
        failed_uses=5,
        status=LearningStatus.archived,
    )  # ignored
    db.commit()

    body = client.get("/reports/weekly", params={"week_start": "2026-11-30"}).json()

    attention = body["items_needing_attention"]
    assert len(attention) == 2
    assert attention[0]["item_id"] == window_failure.id
    assert attention[0]["failures_in_window"] == 1
    assert attention[1]["item_id"] == chronic.id
    assert attention[1]["failures_in_window"] == 0
    assert attention[1]["failed_uses"] == 3


def test_items_needing_attention_is_capped(client, db):
    for index in range(12):
        item = _add_item(db, value=f"item {index}")
        _add_attempt(
            db,
            item,
            outcome=AttemptOutcome.failure,
            created_at=START + timedelta(minutes=index),
        )
    db.commit()

    body = client.get("/reports/weekly", params={"week_start": "2026-11-30"}).json()

    assert len(body["items_needing_attention"]) == 10


def test_empty_week_returns_zeros_and_message(client, db):
    body = client.get(
        "/reports/weekly", params={"week_start": "2020-01-06"}
    ).json()

    assert body["attempts"] == {
        "total": 0,
        "success": 0,
        "partial_success": 0,
        "failure": 0,
        "not_assessable": 0,
    }
    assert body["success_rate"] is None
    assert body["items_reviewed"] == 0
    assert body["error_patterns"] == []
    assert body["items_needing_attention"] == []
    assert body["message"] == "No practice attempts were recorded this week."
    assert not CYRILLIC.search(json.dumps(body, ensure_ascii=False))


def test_default_week_start_is_a_monday(client):
    body = client.get("/reports/weekly").json()

    start = datetime.fromisoformat(body["period"]["start"])
    end = datetime.fromisoformat(body["period"]["end"])
    assert start.weekday() == 0
    assert end - start == timedelta(days=7)
    assert body["period"]["timezone"] == "UTC"


def test_default_week_start_uses_previous_completed_week():
    # Sunday 2026-12-13 belongs to the in-progress week; the completed week
    # starts on 2026-11-30.
    assert default_week_start(date(2026, 12, 13)) == date(2026, 11, 30)
    assert default_week_start(date(2026, 12, 7)) == date(2026, 11, 30)
    assert default_week_start(date(2026, 12, 8)) == date(2026, 11, 30)


def test_non_monday_week_start_is_rejected(client):
    response = client.get(
        "/reports/weekly", params={"week_start": "2026-12-01"}
    )

    assert response.status_code == 422
    assert "Monday" in response.json()["detail"]


def test_malformed_week_start_is_rejected(client):
    response = client.get(
        "/reports/weekly", params={"week_start": "not-a-date"}
    )

    assert response.status_code == 422


def test_report_is_deterministic(client, db):
    item = _add_item(db)
    attempt = _add_attempt(db, item, created_at=START)
    _add_evaluated_drill(
        db, item, attempt, [_grammar("I am agree", "I agree")]
    )
    db.commit()

    first = client.get("/reports/weekly", params={"week_start": "2026-11-30"}).json()
    second = client.get("/reports/weekly", params={"week_start": "2026-11-30"}).json()

    assert first == second
