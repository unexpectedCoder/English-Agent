"""Tests for listing, editing, and deleting learning items.

These exercise the optional word-list endpoints used by ``/app/items``.
"""

from app.models import Attempt, AttemptOutcome, LearningItem
from tests.factories import create_item


def test_items_are_listed_newest_first(client):
    create_item(client, value="first word")
    create_item(client, value="second word")

    body = client.get("/items").json()

    assert [item["value"] for item in body] == ["second word", "first word"]


def test_search_matches_value_definition_explanation_and_tags(client):
    create_item(client, value="on the whole", definition_en="generally")
    create_item(
        client,
        value="at odds",
        definition_en="in disagreement",
        explanation_en="Often used with with.",
        tags=["conflict"],
    )

    assert [
        item["value"]
        for item in client.get("/items", params={"q": "whole"}).json()
    ] == ["on the whole"]
    assert [
        item["value"]
        for item in client.get("/items", params={"q": "disagreement"}).json()
    ] == ["at odds"]
    assert [
        item["value"]
        for item in client.get("/items", params={"q": "Often"}).json()
    ] == ["at odds"]
    assert [
        item["value"]
        for item in client.get("/items", params={"q": "conflict"}).json()
    ] == ["at odds"]


def test_items_can_be_filtered_by_type_and_status(client):
    create_item(client, value="word one", item_type="word")
    expression = create_item(client, value="expression one")
    client.patch(f"/items/{expression['id']}", json={"status": "archived"})

    types = client.get("/items", params={"item_type": "word"}).json()
    assert [item["value"] for item in types] == ["word one"]

    archived = client.get(
        "/items", params={"learning_status": "archived"}
    ).json()
    assert [item["value"] for item in archived] == ["expression one"]


def test_items_support_limit_and_offset(client):
    for index in range(3):
        create_item(client, value=f"item {index}")

    page = client.get("/items", params={"limit": 2}).json()
    rest = client.get("/items", params={"limit": 2, "offset": 2}).json()

    assert len(page) == 2
    assert len(rest) == 1
    assert not ({item["id"] for item in page} & {item["id"] for item in rest})


def test_unknown_item_is_not_found(client):
    assert client.get("/items/999").status_code == 404
    assert client.patch("/items/999", json={"value": "x"}).status_code == 404
    assert client.delete("/items/999").status_code == 404


def test_patch_updates_only_the_given_fields(client):
    item = create_item(client, value="original", definition_en="first meaning")

    response = client.patch(
        f"/items/{item['id']}", json={"definition_en": "new meaning"}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["value"] == "original"
    assert body["definition_en"] == "new meaning"
    assert body["stage"] == "guided"
    assert body["status"] == "new"


def test_patch_strips_and_rejects_blank_values(client):
    item = create_item(client)

    trimmed = client.patch(
        f"/items/{item['id']}", json={"value": "  new value  "}
    )
    assert trimmed.status_code == 200, trimmed.text
    assert trimmed.json()["value"] == "new value"

    blank = client.patch(f"/items/{item['id']}", json={"value": "   "})
    assert blank.status_code == 422
    assert blank.json()["detail"] == "Item text cannot be empty."

    missing = client.patch(f"/items/{item['id']}", json={"value": None})
    assert missing.status_code == 422


def test_patch_clears_optional_fields_with_null(client):
    item = create_item(
        client, explanation_en="A note", source_note="heard in a meeting"
    )

    response = client.patch(
        f"/items/{item['id']}",
        json={"explanation_en": None, "source_note": None},
    )

    assert response.status_code == 200, response.text
    assert response.json()["explanation_en"] is None
    assert response.json()["source_note"] is None


def test_patch_stage_change_resets_progress(client, db):
    item = create_item(client)
    row = db.get(LearningItem, item["id"])
    row.stage_successes = 2
    db.commit()

    updated = client.patch(
        f"/items/{item['id']}", json={"stage": "spontaneous"}
    )

    assert updated.status_code == 200, updated.text
    assert updated.json()["stage"] == "spontaneous"

    db.expire_all()
    assert db.get(LearningItem, item["id"]).stage_successes == 0


def test_patch_round_trips_examples_and_tags(client):
    item = create_item(client)

    response = client.patch(
        f"/items/{item['id']}",
        json={
            "examples": ["One example.", "Two."],
            "tags": ["work", "idiom"],
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["examples"] == ["One example.", "Two."]
    assert body["tags"] == ["work", "idiom"]


def test_delete_removes_the_item_and_its_attempts(client, db):
    item = create_item(client)
    attempt = Attempt(
        item_id=item["id"],
        exercise_type="manual",
        outcome=AttemptOutcome.success,
    )
    db.add(attempt)
    db.commit()
    attempt_id = attempt.id

    response = client.delete(f"/items/{item['id']}")

    assert response.status_code == 204
    assert client.get(f"/items/{item['id']}").status_code == 404
    assert client.get("/items").json() == []

    db.expire_all()
    assert db.get(Attempt, attempt_id) is None
