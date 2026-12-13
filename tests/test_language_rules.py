"""The English-only rule for learner-facing content."""

import json
import re

from tests.factories import (
    RICH_RESPONSE,
    create_item,
    drill_json,
    evaluation_json,
    generate_drill,
)

CYRILLIC = re.compile(r"[\u0400-\u04FF]")


def test_generated_drill_is_english_only(client, fake_llm):
    create_item(client)
    fake_llm.push(drill_json())

    body = client.post("/drills", json={}).json()

    assert not CYRILLIC.search(body["prompt_en"])
    assert not CYRILLIC.search(body["instructions_en"])
    assert body["evaluation"] is None
    assert "answer" not in body  # no model answer is ever returned

    serialized = json.dumps(body, ensure_ascii=False)
    assert "expected_answer" not in serialized
    assert "reference_answer" not in serialized


def test_feedback_and_explanations_are_english_only(client, fake_llm):
    create_item(client)
    drill = generate_drill(client, fake_llm)
    fake_llm.push(
        evaluation_json(
            overall_outcome="partial_success",
            correct=False,
            grammar_errors=[
                {
                    "original": "I would have more time",
                    "correction": "I had more time",
                    "explanation_en": (
                        "After 'if' in the second conditional, use the past "
                        "simple."
                    ),
                    "priority": "high",
                }
            ],
            feedback_to_user=(
                "Say 'If I had more time' instead of 'If I would have more "
                "time'."
            ),
        )
    )

    body = client.post(
        f"/drills/{drill['id']}/response",
        json={"response_text": RICH_RESPONSE},
    ).json()

    evaluation = body["evaluation"]
    assert not CYRILLIC.search(evaluation["feedback_to_user"])
    for error in evaluation["grammar_errors"]:
        assert not CYRILLIC.search(error["explanation_en"])
    assert not CYRILLIC.search(json.dumps(body, ensure_ascii=False))
