"""Drill generation endpoint behaviour."""

from datetime import timedelta

from sqlalchemy import select

from app.llm.prompts import build_generation_prompt
from app.models import Drill, DrillStatus, LearningItem, LearningStage, utc_now
from tests.factories import (
    TARGET,
    create_item,
    drill_json,
    generate_drill,
    make_item,
    spontaneous_drill_json,
    transform_drill_json,
)


def test_generates_a_drill_for_the_next_due_item(client, fake_llm):
    item = create_item(client)
    fake_llm.push(drill_json())

    response = client.post("/drills", json={})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "generated"
    assert body["exercise_type"] == "answer_with_target"
    assert body["target_item_id"] == item["id"]
    assert body["target_item"]["value"] == TARGET
    assert body["target_usage_mode"] == "prompted"
    assert body["evaluation"] is None
    assert body["response_text"] is None
    assert body["expires_at"] is not None
    assert len(fake_llm.calls) == 1


def test_existing_drill_is_reused_by_default(client, fake_llm):
    create_item(client)
    first = generate_drill(client, fake_llm)

    second = client.post("/drills", json={})

    assert second.status_code == 200
    assert second.json()["id"] == first["id"]
    assert len(fake_llm.calls) == 1


def test_reuse_can_be_disabled(client, fake_llm):
    create_item(client)
    first = generate_drill(client, fake_llm)
    fake_llm.push(drill_json())

    second = client.post("/drills", json={"reuse_existing": False})

    assert second.status_code == 201
    assert second.json()["id"] != first["id"]
    assert len(fake_llm.calls) == 2


def test_explicit_item_overrides_the_queue(client, fake_llm):
    create_item(client, value="first item")
    chosen = create_item(client, value="second item")
    fake_llm.push(
        drill_json(
            instructions_en=(
                "Answer in two sentences. Use 'second item' naturally."
            )
        )
    )

    response = client.post("/drills", json={"item_id": chosen["id"]})

    assert response.status_code == 201
    assert response.json()["target_item_id"] == chosen["id"]


def test_explicit_item_can_be_practised_before_it_is_due(client, fake_llm, db):
    item = create_item(client)
    row = db.get(LearningItem, item["id"])
    row.next_review_at = utc_now() + timedelta(days=30)
    db.commit()
    fake_llm.push(drill_json())

    response = client.post("/drills", json={"item_id": item["id"]})

    assert response.status_code == 201, response.text
    assert response.json()["target_item_id"] == item["id"]

    # The item is still not due, so the queue finds nothing to review.
    assert client.post("/drills", json={}).status_code == 404


def test_no_due_items_returns_404(client, fake_llm):
    response = client.post("/drills", json={})

    assert response.status_code == 404
    assert "due" in response.json()["detail"].lower()
    assert fake_llm.calls == []


def test_missing_item_returns_404(client, fake_llm):
    response = client.post("/drills", json={"item_id": 999})

    assert response.status_code == 404
    assert fake_llm.calls == []


def test_archived_item_cannot_be_targeted(client, fake_llm):
    item = create_item(client)
    client.patch(f"/items/{item['id']}", json={"status": "archived"})

    response = client.post("/drills", json={"item_id": item["id"]})

    assert response.status_code == 404
    assert fake_llm.calls == []


def test_unsupported_item_type_is_rejected(client, fake_llm):
    item = create_item(
        client,
        item_type="pronunciation",
        value="th sound",
        definition_en=None,
    )

    response = client.post("/drills", json={"item_id": item["id"]})

    assert response.status_code == 422
    assert fake_llm.calls == []


def test_invalid_json_is_repaired_before_the_drill_is_created(client, fake_llm):
    create_item(client)
    fake_llm.push("this is not json")
    fake_llm.push(drill_json())

    response = client.post("/drills", json={})

    assert response.status_code == 201
    assert len(fake_llm.calls) == 2


def test_instructions_without_the_target_trigger_a_repair(client, fake_llm):
    create_item(client)
    fake_llm.push(drill_json(instructions_en="Answer in two short sentences."))
    fake_llm.push(drill_json())

    response = client.post("/drills", json={})

    assert response.status_code == 201
    assert len(fake_llm.calls) == 2


def test_sample_sentence_in_instructions_triggers_a_repair(client, fake_llm):
    create_item(client)
    fake_llm.push(
        drill_json(
            instructions_en=(
                "Use 'to a certain extent' naturally. For example, you can "
                "say 'To a certain extent, I agree'."
            )
        )
    )
    fake_llm.push(drill_json())

    response = client.post("/drills", json={})

    assert response.status_code == 201
    assert len(fake_llm.calls) == 2
    assert "sample answer" in fake_llm.calls[1]["user"]


def test_generation_failure_is_recorded_and_returns_502(client, fake_llm, db):
    create_item(client)
    fake_llm.push("bad")
    fake_llm.push("bad")
    fake_llm.push("bad")

    response = client.post("/drills", json={})

    assert response.status_code == 502
    db.expire_all()
    failed = db.scalars(
        select(Drill).where(Drill.status == DrillStatus.failed)
    ).all()
    assert len(failed) == 1
    assert failed[0].prompt_en is None
    assert failed[0].llm_raw_output == "bad"
    assert failed[0].error_note

    listing = client.get("/drills", params={"status": "failed"})
    assert listing.status_code == 200
    assert len(listing.json()) == 1
    assert listing.json()[0]["status"] == "failed"


def test_expired_drill_is_not_reused(client, fake_llm, db):
    create_item(client)
    first = generate_drill(client, fake_llm)

    drill = db.get(Drill, first["id"])
    drill.expires_at = utc_now() - timedelta(hours=1)
    db.commit()

    fake_llm.push(drill_json())
    second = client.post("/drills", json={})

    assert second.status_code == 201
    assert second.json()["id"] != first["id"]
    assert len(fake_llm.calls) == 2


def _advance_item(db, item, stage):
    row = db.get(LearningItem, item["id"])
    row.stage = stage
    db.commit()


def test_advanced_item_generates_a_spontaneous_drill(client, fake_llm, db):
    item = create_item(client)
    _advance_item(db, item, LearningStage.spontaneous)

    fake_llm.push(spontaneous_drill_json())
    response = client.post("/drills", json={})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["target_usage_mode"] == "spontaneous"
    assert TARGET.lower() not in body["prompt_en"].lower()
    assert TARGET.lower() not in body["instructions_en"].lower()


def test_explicit_prompted_mode_is_honored_for_advanced_item(
    client, fake_llm, db
):
    item = create_item(client)
    _advance_item(db, item, LearningStage.delayed)

    fake_llm.push(drill_json())
    response = client.post("/drills", json={"target_usage_mode": "prompted"})

    assert response.status_code == 201
    assert response.json()["target_usage_mode"] == "prompted"


def test_spontaneous_target_leak_triggers_a_repair(client, fake_llm, db):
    item = create_item(client)
    _advance_item(db, item, LearningStage.spontaneous)

    fake_llm.push(drill_json())  # names the target, invalid for spontaneous
    fake_llm.push(spontaneous_drill_json())

    response = client.post("/drills", json={})

    assert response.status_code == 201, response.text
    assert len(fake_llm.calls) == 2
    assert "may mention the target" in fake_llm.calls[1]["user"]


def test_spontaneous_generation_uses_the_spontaneous_system_prompt():
    item = make_item()

    spontaneous_system, _ = build_generation_prompt(
        item=item,
        exercise_type="answer_with_target",
        target_usage_mode="spontaneous",
        recent_prompts=[],
        learning_stage="spontaneous",
    )
    prompted_system, _ = build_generation_prompt(
        item=item,
        exercise_type="answer_with_target",
        target_usage_mode="prompted",
        recent_prompts=[],
        learning_stage="guided",
    )

    assert "This is a spontaneous drill" in spontaneous_system
    assert "This is a spontaneous drill" not in prompted_system


def test_controlled_item_generates_a_transformation_drill(
    client, fake_llm, db
):
    item = create_item(client)
    _advance_item(db, item, LearningStage.controlled)

    fake_llm.push(transform_drill_json())
    response = client.post("/drills", json={})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["exercise_type"] == "transform_sentence"
    assert body["target_usage_mode"] == "prompted"
    assert TARGET.lower() not in body["prompt_en"].lower()
    assert TARGET.lower() in body["instructions_en"].lower()


def test_recognition_item_generates_a_transformation_drill(
    client, fake_llm, db
):
    item = create_item(client)
    _advance_item(db, item, LearningStage.recognition)

    fake_llm.push(transform_drill_json())
    response = client.post("/drills", json={})

    assert response.status_code == 201, response.text
    assert response.json()["exercise_type"] == "transform_sentence"


def test_explicit_transform_is_honored(client, fake_llm):
    create_item(client)
    fake_llm.push(transform_drill_json())

    response = client.post(
        "/drills", json={"exercise_type": "transform_sentence"}
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["exercise_type"] == "transform_sentence"
    assert body["target_usage_mode"] == "prompted"


def test_transform_with_spontaneous_mode_is_rejected(client, fake_llm):
    create_item(client)

    response = client.post(
        "/drills",
        json={
            "exercise_type": "transform_sentence",
            "target_usage_mode": "spontaneous",
        },
    )

    assert response.status_code == 422
    assert "prompted" in response.json()["detail"]
    assert fake_llm.calls == []


def test_wrong_exercise_type_triggers_a_repair(client, fake_llm):
    create_item(client)
    fake_llm.push(drill_json())  # answer_with_target, not the requested type
    fake_llm.push(transform_drill_json())

    response = client.post(
        "/drills", json={"exercise_type": "transform_sentence"}
    )

    assert response.status_code == 201, response.text
    assert len(fake_llm.calls) == 2
    assert response.json()["exercise_type"] == "transform_sentence"


def test_transform_prompt_with_target_triggers_a_repair(client, fake_llm):
    create_item(client)
    fake_llm.push(
        transform_drill_json(prompt_en=f"I agree with you {TARGET}.")
    )
    fake_llm.push(transform_drill_json())

    response = client.post(
        "/drills", json={"exercise_type": "transform_sentence"}
    )

    assert response.status_code == 201, response.text
    assert len(fake_llm.calls) == 2
    assert "must not contain the target" in fake_llm.calls[1]["user"]


def test_transform_and_answer_drills_are_not_reused_across_types(
    client, fake_llm
):
    create_item(client)
    first = generate_drill(client, fake_llm)  # answer_with_target

    fake_llm.push(transform_drill_json())
    second = client.post(
        "/drills", json={"exercise_type": "transform_sentence"}
    )

    assert second.status_code == 201, second.text
    assert second.json()["id"] != first["id"]


def test_transform_generation_uses_the_transform_system_prompt():
    item = make_item()

    transform_system, _ = build_generation_prompt(
        item=item,
        exercise_type="transform_sentence",
        target_usage_mode="prompted",
        recent_prompts=[],
        learning_stage="controlled",
    )

    assert "controlled-transformation" in transform_system
    assert 'exercise_type must be "transform_sentence"' in transform_system
