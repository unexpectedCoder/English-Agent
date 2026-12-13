"""Shared object builders for tests."""

import json
from datetime import UTC, datetime

from app.models import (
    LearningItem,
    LearningItemType,
    LearningStage,
    LearningStatus,
    utc_now,
)

TARGET = "to a certain extent"

RICH_RESPONSE = (
    "I agree to a certain extent, but I still prefer meeting people in person."
)


def parse_utc(value: str) -> datetime:
    """Parse an API datetime, treating naive values as UTC."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def make_item(**overrides) -> LearningItem:
    """Build an unsaved ``LearningItem`` with sane defaults.

    Column defaults are applied on insert, so tests set them explicitly to
    keep pure scheduling tests independent of the database.
    """
    values = {
        "item_type": LearningItemType.expression,
        "value": TARGET,
        "definition_en": "partly; in some ways",
        "explanation_en": None,
        "pattern": None,
        "examples_json": "[]",
        "tags_json": "[]",
        "source": "manual",
        "source_note": None,
        "status": LearningStatus.new,
        "stage": LearningStage.guided,
        "stage_successes": 0,
        "strength": 0.0,
        "successful_uses": 0,
        "failed_uses": 0,
        "last_error": None,
        "next_review_at": utc_now(),
        "last_reviewed_at": None,
    }
    values.update(overrides)
    return LearningItem(**values)


def drill_json(
    prompt_en: str = "Do you think people should work from home more often?",
    instructions_en: str = (
        "Answer in two or three sentences. Use the expression "
        f"'{TARGET}' naturally."
    ),
    exercise_type: str = "answer_with_target",
) -> str:
    return json.dumps(
        {
            "exercise_type": exercise_type,
            "prompt_en": prompt_en,
            "instructions_en": instructions_en,
        }
    )


def spontaneous_drill_json(
    prompt_en: str = "Tell me about a decision you made recently.",
    instructions_en: str = (
        "Answer in two or three sentences in your own words."
    ),
) -> str:
    """A drill that never names the target, as spontaneous mode requires."""
    return drill_json(prompt_en=prompt_en, instructions_en=instructions_en)


def transform_drill_json(
    prompt_en: str = "Most people prefer to work from home these days.",
    instructions_en: str = (
        "Rewrite the sentence so it uses the expression "
        f"'{TARGET}' naturally. Keep the meaning close to the original."
    ),
) -> str:
    """A controlled transformation: rewrite one sentence to use the target."""
    return drill_json(
        prompt_en=prompt_en,
        instructions_en=instructions_en,
        exercise_type="transform_sentence",
    )


def evaluation_json(
    overall_outcome: str = "success",
    used: bool = True,
    correct: bool = True,
    appropriate: bool = True,
    grammar_errors: list[dict] | None = None,
    vocabulary_feedback: list[dict] | None = None,
    feedback_to_user: str = (
        "That use of the target is clear. Keep the same structure next time."
    ),
    not_assessable_reason: str | None = None,
) -> str:
    return json.dumps(
        {
            "overall_outcome": overall_outcome,
            "target_usage": {
                "used": used,
                "correct": correct,
                "appropriate": appropriate,
            },
            "grammar_errors": grammar_errors or [],
            "vocabulary_feedback": vocabulary_feedback or [],
            "feedback_to_user": feedback_to_user,
            "not_assessable_reason": not_assessable_reason,
        }
    )


def create_item(client, **overrides) -> dict:
    """Create an item through the public API and return its response."""
    payload = {
        "item_type": "expression",
        "value": TARGET,
        "definition_en": "partly; in some ways",
    }
    payload.update(overrides)
    response = client.post("/items", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def generate_drill(client, fake_llm, **payload) -> dict:
    """Generate a drill with a scripted valid model response."""
    fake_llm.push(drill_json())
    response = client.post("/drills", json=payload)
    assert response.status_code in (200, 201), response.text
    return response.json()
