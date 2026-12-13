"""Submitting responses: evaluation, Attempt creation, and lifecycle rules."""

from datetime import timedelta

from app.models import Drill, DrillStatus, LearningItem, LearningStage, utc_now
from tests.factories import (
    TARGET,
    create_item,
    evaluation_json,
    generate_drill,
    parse_utc,
    spontaneous_drill_json,
)

GOOD_RESPONSE = (
    "I agree to a certain extent, but I still prefer meeting people in person."
)


def _submit(client, drill, text=GOOD_RESPONSE):
    return client.post(
        f"/drills/{drill['id']}/response", json={"response_text": text}
    )


def test_submission_creates_attempt_and_reschedules(client, fake_llm):
    item = create_item(client)
    drill = generate_drill(client, fake_llm)
    fake_llm.push(evaluation_json(feedback_to_user="Clear and natural."))

    response = _submit(client, drill)

    assert response.status_code == 200, response.text
    body = response.json()

    assert body["drill"]["status"] == "evaluated"
    assert body["drill"]["response_text"] == GOOD_RESPONSE
    assert body["evaluation"]["target_usage"]["mode"] == "prompted"
    assert body["evaluation"]["feedback_to_user"] == "Clear and natural."

    assert body["attempt"]["outcome"] == "success"
    assert body["attempt"]["used_target"] is True
    assert body["attempt"]["correct"] is True
    assert body["attempt"]["appropriate"] is True

    assert body["item"]["id"] == item["id"]
    assert body["item"]["successful_uses"] == 1
    assert body["item"]["strength"] > 0
    assert body["item"]["last_reviewed_at"] is not None
    next_review = parse_utc(body["item"]["next_review_at"])
    assert next_review > utc_now()

    attempts = client.get(f"/items/{item['id']}/attempts").json()
    assert len(attempts) == 1


def test_missing_target_counts_as_failure_for_prompted_drill(client, fake_llm):
    item = create_item(client)
    drill = generate_drill(client, fake_llm)
    fake_llm.push(
        evaluation_json(
            overall_outcome="failure",
            used=False,
            correct=False,
            appropriate=False,
            feedback_to_user=(
                f"Your answer did not use '{TARGET}'. Try it again in a new "
                "sentence."
            ),
        )
    )

    body = _submit(client, drill).json()

    assert body["attempt"]["outcome"] == "failure"
    assert body["attempt"]["used_target"] is False
    assert body["item"]["failed_uses"] == 1
    assert body["item"]["successful_uses"] == 0


def test_grammar_error_becomes_item_error_note(client, fake_llm):
    create_item(client)
    drill = generate_drill(client, fake_llm)
    fake_llm.push(
        evaluation_json(
            overall_outcome="partial_success",
            correct=False,
            grammar_errors=[
                {
                    "original": "If I would have more time",
                    "correction": "If I had more time",
                    "explanation_en": (
                        "In the second conditional, use the past simple "
                        "after 'if'."
                    ),
                    "priority": "high",
                }
            ],
            feedback_to_user="Say 'If I had more time' rather than 'If I would have more time'.",
        )
    )

    body = _submit(client, drill).json()

    assert body["attempt"]["outcome"] == "partial_success"
    assert body["attempt"]["error_note"] == (
        "If I would have more time → If I had more time"
    )
    assert body["item"]["last_error"] == (
        "If I would have more time → If I had more time"
    )


def test_not_assessable_does_not_penalise_the_item(client, fake_llm):
    create_item(client)
    drill = generate_drill(client, fake_llm)
    fake_llm.push(
        evaluation_json(
            overall_outcome="not_assessable",
            used=False,
            correct=False,
            appropriate=False,
            feedback_to_user="Please answer in at least two full sentences.",
            not_assessable_reason="The response is too short to judge.",
        )
    )

    body = _submit(client, drill).json()

    assert body["attempt"]["outcome"] == "not_assessable"
    assert body["item"]["successful_uses"] == 0
    assert body["item"]["failed_uses"] == 0
    next_review = parse_utc(body["item"]["next_review_at"])
    assert next_review - utc_now() < timedelta(days=2)


def test_second_submission_is_rejected(client, fake_llm):
    create_item(client)
    drill = generate_drill(client, fake_llm)
    fake_llm.push(evaluation_json())
    assert _submit(client, drill).status_code == 200

    second = _submit(client, drill)

    assert second.status_code == 409
    assert "already" in second.json()["detail"].lower()


def test_short_response_is_rejected_without_an_llm_call(client, fake_llm):
    create_item(client)
    drill = generate_drill(client, fake_llm)

    response = _submit(client, drill, text="Yes.")

    assert response.status_code == 422
    assert "too short" in response.json()["detail"].lower()
    assert len(fake_llm.calls) == 1

    fetched = client.get(f"/drills/{drill['id']}").json()
    assert fetched["status"] == "generated"
    assert fetched["response_text"] is None


def test_expired_drill_cannot_be_answered(client, fake_llm, db):
    create_item(client)
    drill = generate_drill(client, fake_llm)

    row = db.get(Drill, drill["id"])
    row.expires_at = utc_now() - timedelta(minutes=1)
    db.commit()

    response = _submit(client, drill)

    assert response.status_code == 409
    assert "expired" in response.json()["detail"].lower()

    db.expire_all()
    assert db.get(Drill, drill["id"]).status == DrillStatus.expired
    assert client.get(f"/drills/{drill['id']}").json()["status"] == "expired"
    assert len(fake_llm.calls) == 1


def test_cancelled_drill_cannot_be_answered(client, fake_llm):
    create_item(client)
    drill = generate_drill(client, fake_llm)

    cancelled = client.post(f"/drills/{drill['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"

    assert _submit(client, drill).status_code == 409


def test_evaluated_drill_cannot_be_cancelled(client, fake_llm):
    create_item(client)
    drill = generate_drill(client, fake_llm)
    fake_llm.push(evaluation_json())
    assert _submit(client, drill).status_code == 200

    response = client.post(f"/drills/{drill['id']}/cancel")

    assert response.status_code == 409


def test_evaluation_failure_is_retryable(client, fake_llm, db):
    item = create_item(client)
    drill = generate_drill(client, fake_llm)
    fake_llm.push("broken")
    fake_llm.push("broken")
    fake_llm.push("broken")

    failed = _submit(client, drill)

    assert failed.status_code == 502
    db.expire_all()
    row = db.get(Drill, drill["id"])
    assert row.status == DrillStatus.answered
    assert row.evaluation_json is None
    assert row.error_note
    assert row.response_text == GOOD_RESPONSE

    fetched = client.get(f"/drills/{drill['id']}").json()
    assert fetched["status"] == "answered"
    assert fetched["evaluation"] is None

    fake_llm.push(evaluation_json())
    retried = _submit(client, drill)

    assert retried.status_code == 200, retried.text
    assert retried.json()["drill"]["status"] == "evaluated"
    assert retried.json()["item"]["successful_uses"] == 1
    attempts = client.get(f"/items/{item['id']}/attempts").json()
    assert len(attempts) == 1


def test_unknown_drill_returns_404(client):
    assert (
        client.get("/drills/999").status_code == 404
    )
    assert (
        client.post(
            "/drills/999/response", json={"response_text": GOOD_RESPONSE}
        ).status_code
        == 404
    )


def test_listing_drills_filters_by_status_and_item(client, fake_llm):
    item = create_item(client)
    drill = generate_drill(client, fake_llm)

    by_status = client.get("/drills", params={"status": "generated"})
    assert [entry["id"] for entry in by_status.json()] == [drill["id"]]

    by_item = client.get("/drills", params={"item_id": item["id"]})
    assert [entry["id"] for entry in by_item.json()] == [drill["id"]]

    assert client.get("/drills", params={"status": "failed"}).json() == []


def _spontaneous_drill(client, fake_llm, db, *, stage_successes=0):
    item = create_item(client)
    row = db.get(LearningItem, item["id"])
    row.stage = LearningStage.spontaneous
    row.stage_successes = stage_successes
    db.commit()

    fake_llm.push(spontaneous_drill_json())
    drill = client.post("/drills", json={}).json()
    assert drill["target_usage_mode"] == "spontaneous"
    return item, drill


def test_spontaneous_absence_is_not_a_failure(client, fake_llm, db):
    _, drill = _spontaneous_drill(client, fake_llm, db)
    fake_llm.push(
        evaluation_json(
            overall_outcome="failure",
            used=False,
            correct=False,
            appropriate=False,
            feedback_to_user=(
                "The target did not come up, so there is nothing to assess."
            ),
        )
    )

    body = _submit(client, drill).json()

    assert body["attempt"]["outcome"] == "not_assessable"
    assert body["evaluation"]["overall_outcome"] == "not_assessable"
    assert body["evaluation"]["not_assessable_reason"]
    assert body["item"]["failed_uses"] == 0
    assert body["item"]["stage"] == "spontaneous"


def test_spontaneous_success_advances_the_stage(client, fake_llm, db):
    _, drill = _spontaneous_drill(client, fake_llm, db, stage_successes=1)
    fake_llm.push(evaluation_json())

    body = _submit(client, drill).json()

    assert body["attempt"]["outcome"] == "success"
    assert body["item"]["stage"] == "delayed"


def test_item_stage_is_exposed_and_can_be_changed(client, fake_llm, db):
    item = create_item(client)
    assert item["stage"] == "guided"

    row = db.get(LearningItem, item["id"])
    row.stage_successes = 1
    db.commit()

    updated = client.patch(
        f"/items/{item['id']}", json={"stage": "spontaneous"}
    )

    assert updated.status_code == 200
    assert updated.json()["stage"] == "spontaneous"

    db.expire_all()
    assert db.get(LearningItem, item["id"]).stage_successes == 0
