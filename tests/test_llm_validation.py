"""Structured-output validation and the bounded repair loop."""

import json

import pytest
from pydantic import ValidationError

from app.llm.protocol import LLMOutputError, LLMTransportError
from app.llm.runner import call_llm_json, extract_json_object
from app.llm.schemas import (
    EvaluationPayload,
    GeneratedDrillPayload,
    limit_corrections,
)
from tests.factories import TARGET
from tests.fake_llm import FakeLLMClient

VALID_DRILL = {
    "exercise_type": "answer_with_target",
    "prompt_en": "Do you think people should work from home more often?",
    "instructions_en": (
        f"Answer in two or three sentences. Use the expression '{TARGET}' "
        "naturally."
    ),
}

VALID_TRANSFORM_DRILL = {
    "exercise_type": "transform_sentence",
    "prompt_en": "Most people prefer to work from home these days.",
    "instructions_en": (
        f"Rewrite the sentence so it uses the expression '{TARGET}' "
        "naturally."
    ),
}

VALID_EVALUATION = {
    "overall_outcome": "success",
    "target_usage": {"used": True, "correct": True, "appropriate": True},
    "grammar_errors": [],
    "vocabulary_feedback": [],
    "feedback_to_user": "That use of the target is clear.",
    "not_assessable_reason": None,
}


def run_drill_validation(fake: FakeLLMClient, semantic_check=None):
    return call_llm_json(
        client=fake,
        schema=GeneratedDrillPayload,
        system="system",
        user="user",
        max_attempts=3,
        backoff_seconds=0.0,
        semantic_check=semantic_check,
    )


def test_extract_json_object_handles_fences_and_prose():
    assert extract_json_object('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert extract_json_object('Sure: {"a": 1} done') == '{"a": 1}'


def test_extract_json_object_rejects_plain_text():
    with pytest.raises(ValueError):
        extract_json_object("no json here")


def test_valid_output_is_returned_on_first_attempt():
    fake = FakeLLMClient([json.dumps(VALID_DRILL)])
    result = run_drill_validation(fake)

    assert result.attempts == 1
    assert result.payload.prompt_en == VALID_DRILL["prompt_en"]
    assert len(fake.calls) == 1


def test_transform_payload_is_accepted():
    fake = FakeLLMClient([json.dumps(VALID_TRANSFORM_DRILL)])
    result = run_drill_validation(fake)

    assert result.payload.exercise_type == "transform_sentence"
    assert result.attempts == 1


def test_unknown_exercise_type_is_rejected_by_schema():
    payload = dict(VALID_DRILL, exercise_type="gap_fill")
    fake = FakeLLMClient([json.dumps(payload)] * 3)

    with pytest.raises(LLMOutputError):
        run_drill_validation(fake)


def test_invalid_json_is_repaired():
    fake = FakeLLMClient(["not json", json.dumps(VALID_DRILL)])
    result = run_drill_validation(fake)

    assert result.attempts == 2
    assert "rejected" in fake.calls[1]["user"]
    assert "Previous output" in fake.calls[1]["user"]


def test_exhausted_retries_raise_output_error_with_diagnostics():
    fake = FakeLLMClient(["nope", "nope", "nope"])
    with pytest.raises(LLMOutputError) as info:
        run_drill_validation(fake)

    assert info.value.attempts == 3
    assert info.value.raw_output == "nope"
    assert info.value.problems
    assert len(fake.calls) == 3


def test_transport_error_is_retried():
    fake = FakeLLMClient(
        [LLMTransportError("timeout"), json.dumps(VALID_DRILL)]
    )
    result = run_drill_validation(fake)

    assert result.attempts == 2


def test_cyrillic_in_generated_text_is_rejected():
    bad = dict(VALID_DRILL, prompt_en="Тебе нравится удалённая работа?")
    fake = FakeLLMClient([json.dumps(bad, ensure_ascii=False), json.dumps(VALID_DRILL)])

    result = run_drill_validation(fake)

    assert result.attempts == 2
    assert result.payload.prompt_en == VALID_DRILL["prompt_en"]


def test_semantic_check_problems_trigger_repair():
    without_target = dict(
        VALID_DRILL, instructions_en="Answer in two or three sentences."
    )
    fake = FakeLLMClient([json.dumps(without_target), json.dumps(VALID_DRILL)])

    def check(payload):
        if TARGET.lower() in payload.instructions_en.lower():
            return []
        return ["instructions_en must quote the target"]

    result = run_drill_validation(fake, semantic_check=check)

    assert result.attempts == 2
    assert "quote the target" in fake.calls[1]["user"]


def test_not_assessable_requires_a_reason():
    payload = dict(
        VALID_EVALUATION,
        overall_outcome="not_assessable",
        not_assessable_reason=None,
    )
    with pytest.raises(ValidationError):
        EvaluationPayload.model_validate(payload)


def test_reason_is_dropped_for_assessable_outcomes():
    payload = EvaluationPayload.model_validate(
        dict(VALID_EVALUATION, not_assessable_reason="should disappear")
    )
    assert payload.not_assessable_reason is None


def test_unused_target_forces_correct_and_appropriate_false():
    payload = EvaluationPayload.model_validate(
        {
            **VALID_EVALUATION,
            "target_usage": {
                "used": False,
                "correct": True,
                "appropriate": True,
            },
        }
    )
    assert payload.target_usage.correct is False
    assert payload.target_usage.appropriate is False


def test_limit_corrections_keeps_two_highest_priority():
    payload = EvaluationPayload.model_validate(
        {
            **VALID_EVALUATION,
            "grammar_errors": [
                {
                    "original": "a",
                    "correction": "b",
                    "explanation_en": "low priority",
                    "priority": "low",
                },
                {
                    "original": "c",
                    "correction": "d",
                    "explanation_en": "high priority",
                    "priority": "high",
                },
            ],
            "vocabulary_feedback": [
                {
                    "original": "e",
                    "suggestion": "f",
                    "priority": "medium",
                },
                {"original": "g", "suggestion": "h", "priority": "low"},
            ],
        }
    )

    limited = limit_corrections(payload, max_total=2)

    assert len(limited.grammar_errors) == 1
    assert limited.grammar_errors[0].priority == "high"
    assert len(limited.vocabulary_feedback) == 1
    assert limited.vocabulary_feedback[0].priority == "medium"
