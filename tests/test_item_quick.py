"""``POST /items/quick``: one free-form input turned into a learning item.

Every test uses the scripted fake LLM, so nothing here reaches the network.
"""

import json
from typing import get_args

from app.drill_service import SUPPORTED_TARGET_TYPES
from app.item_intake import NOT_ENGLISH_DETAIL, UNAVAILABLE_DETAIL
from app.llm.protocol import LLMConfigError
from app.llm.schemas import DrillableItemType
from app.models import utc_now
from tests.factories import parse_utc

TEXT = "on the whole"


def quick_json(**overrides) -> str:
    payload = {
        "valid": True,
        "value": TEXT,
        "context": None,
        "item_type": "expression",
        "definition_en": "generally; mostly",
        "explanation_en": None,
        "reason_en": None,
    }
    payload.update(overrides)
    return json.dumps(payload)


def _quick(client, text=TEXT):
    return client.post("/items/quick", json={"text": text})


def test_drillable_types_match_the_server_allowlist():
    """The intake Literal must never drift from what drills can target."""

    assert set(get_args(DrillableItemType)) == {
        item_type.value for item_type in SUPPORTED_TARGET_TYPES
    }


def test_quick_add_creates_an_immediately_due_item(client, fake_llm):
    fake_llm.push(quick_json())

    response = _quick(client)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["value"] == TEXT
    assert body["item_type"] == "expression"
    assert body["definition_en"] == "generally; mostly"
    assert body["explanation_en"] is None
    assert body["stage"] == "guided"
    assert body["status"] == "new"
    assert body["source"] == "quick_add"
    assert body["source_note"] is None
    assert parse_utc(body["next_review_at"]) <= utc_now()

    assert client.get("/today").json()["total_due"] == 1

    # The learner's words and the requested schema reach the model.
    user = fake_llm.calls[0]["user"]
    assert TEXT in user
    assert "prepare_learning_item" in user


def test_quick_add_keeps_the_context_and_classification(client, fake_llm):
    text = "on the whole - I heard it in a meeting"
    fake_llm.push(
        quick_json(
            context="I heard it in a meeting",
            item_type="idiom",
            definition_en="in general, considering everything",
            explanation_en="Often appears at the start of a sentence.",
        )
    )

    response = _quick(client, text)

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["source_note"] == "I heard it in a meeting"
    assert body["item_type"] == "idiom"
    assert body["explanation_en"] == (
        "Often appears at the start of a sentence."
    )
    assert text in fake_llm.calls[0]["user"]


def test_quick_add_repairs_a_value_that_was_not_copied_verbatim(
    client, fake_llm
):
    fake_llm.push(quick_json(value="on the whole"))
    fake_llm.push(quick_json(value="in a nutshell"))

    response = _quick(client, "in a nutshell")

    assert response.status_code == 201, response.text
    assert response.json()["value"] == "in a nutshell"
    assert len(fake_llm.calls) == 2
    assert "copied verbatim" in fake_llm.calls[1]["user"]


def test_quick_add_accepts_different_capitalisation(client, fake_llm):
    fake_llm.push(quick_json(value="on the whole"))

    response = _quick(client, "On the whole")

    assert response.status_code == 201, response.text
    assert response.json()["value"] == "on the whole"


def test_quick_add_strips_quotes_around_the_value(client, fake_llm):
    fake_llm.push(quick_json(value='"on the whole"'))

    response = _quick(client)

    assert response.status_code == 201, response.text
    assert response.json()["value"] == "on the whole"
    assert len(fake_llm.calls) == 1


def test_exhausted_repairs_are_503_and_store_nothing(client, fake_llm):
    for _ in range(3):
        fake_llm.push(quick_json(value="something else"))

    response = _quick(client)

    assert response.status_code == 503
    assert response.json()["detail"] == UNAVAILABLE_DETAIL
    assert client.get("/items").json() == []


def test_rejected_input_is_422_and_stores_nothing(client, fake_llm):
    fake_llm.push(
        quick_json(
            valid=False,
            value=None,
            item_type=None,
            definition_en=None,
            reason_en="The input is not an English word or phrase.",
        )
    )

    response = _quick(client, "asdf qwer")

    assert response.status_code == 422
    assert response.json()["detail"] == NOT_ENGLISH_DETAIL
    assert client.get("/items").json() == []


def test_unconfigured_llm_is_503_and_stores_nothing(client, fake_llm):
    fake_llm.push(LLMConfigError("The LLM provider is not configured."))

    response = _quick(client)

    assert response.status_code == 503
    assert client.get("/items").json() == []


def test_cyrillic_output_is_rejected_and_stores_nothing(client, fake_llm):
    for _ in range(3):
        fake_llm.push(quick_json(value="наконец"))

    response = _quick(client, "наконец")

    assert response.status_code == 503
    assert client.get("/items").json() == []


def test_unsupported_item_type_is_rejected_and_stores_nothing(
    client, fake_llm
):
    for _ in range(3):
        fake_llm.push(quick_json(item_type="topic"))

    response = _quick(client)

    assert response.status_code == 503
    assert client.get("/items").json() == []


def test_missing_definition_is_rejected_and_stores_nothing(client, fake_llm):
    for _ in range(3):
        fake_llm.push(quick_json(definition_en=None))

    response = _quick(client)

    assert response.status_code == 503
    assert client.get("/items").json() == []


def test_blank_input_is_unprocessable_without_calling_the_model(
    client, fake_llm
):
    response = _quick(client, "   ")

    assert response.status_code == 422
    assert response.json()["detail"] == "Say or type a word or phrase first."
    assert fake_llm.calls == []
    assert client.get("/items").json() == []
