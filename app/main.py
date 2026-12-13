"""FastAPI application exposing the English learning review API.

Routes cover creating and managing learning items, fetching the daily
review queue, and recording review attempts that update the item's
spaced-repetition state.
"""

import json
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.database import Base, engine, get_db
from app.models import Attempt, LearningItem, LearningStatus
from app.schemas import (
    AttemptCreate,
    AttemptRead,
    LearningItemCreate,
    LearningItemRead,
    LearningItemUpdate,
    TodayResponse,
)
from app.services import update_item_after_attempt

DbDep = Annotated[Session, Depends(get_db)]

Base.metadata.create_all(bind=engine)

app = FastAPI(
    title="English Agent",
    version="0.2.0",
    description="Personal English learning memory and review API.",
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def item_to_read(item: LearningItem) -> LearningItemRead:
    """Convert an ORM ``LearningItem`` to its API response schema.

    Decodes the JSON-backed ``examples_json``/``tags_json`` columns into
    plain lists while copying the remaining fields.
    """
    return LearningItemRead(
        id=item.id,
        item_type=item.item_type,
        value=item.value,
        definition_en=item.definition_en,
        explanation_en=item.explanation_en,
        pattern=item.pattern,
        examples=json.loads(item.examples_json),
        tags=json.loads(item.tags_json),
        source=item.source,
        source_note=item.source_note,
        status=item.status,
        strength=item.strength,
        successful_uses=item.successful_uses,
        failed_uses=item.failed_uses,
        last_error=item.last_error,
        next_review_at=item.next_review_at,
        last_reviewed_at=item.last_reviewed_at,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def attempt_to_read(attempt: Attempt) -> AttemptRead:
    """Convert an ORM ``Attempt`` to its API response schema."""
    return AttemptRead(
        id=attempt.id,
        item_id=attempt.item_id,
        exercise_type=attempt.exercise_type,
        response_text=attempt.response_text,
        outcome=attempt.outcome,
        used_target=attempt.used_target,
        correct=attempt.correct,
        appropriate=attempt.appropriate,
        feedback_en=attempt.feedback_en,
        error_note=attempt.error_note,
        created_at=attempt.created_at,
    )


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness probe used by the container/orchestrator."""
    return {"status": "ok"}


@app.get("/")
async def root() -> dict[str, str]:
    """Human-friendly landing endpoint confirming the service is up."""
    return {
        "service": "english-agent",
        "message": "The service is running.",
    }


@app.post(
    "/items",
    response_model=LearningItemRead,
    status_code=status.HTTP_201_CREATED,
)
def create_item(
    payload: LearningItemCreate,
    db: DbDep,
) -> LearningItemRead:
    """Create a new learning item, scheduled for review immediately."""
    item = LearningItem(
        item_type=payload.item_type,
        value=payload.value.strip(),
        definition_en=payload.definition_en,
        explanation_en=payload.explanation_en,
        pattern=payload.pattern,
        examples_json=json.dumps(payload.examples),
        tags_json=json.dumps(payload.tags),
        source=payload.source,
        source_note=payload.source_note,
        status=LearningStatus.new,
        next_review_at=utc_now(),
    )

    db.add(item)
    db.commit()
    db.refresh(item)

    return item_to_read(item)


@app.get("/items", response_model=list[LearningItemRead])
def list_items(
    db: DbDep,
    q: str | None = Query(default=None, min_length=1),
    item_type: str | None = None,
    learning_status: LearningStatus | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[LearningItemRead]:
    """List learning items, optionally filtered by a search term,
    item type, or learning status, with pagination."""
    statement = select(LearningItem).order_by(LearningItem.created_at.desc())

    if q:
        search = f"%{q.strip()}%"
        statement = statement.where(
            or_(
                LearningItem.value.ilike(search),
                LearningItem.definition_en.ilike(search),
                LearningItem.explanation_en.ilike(search),
                LearningItem.tags_json.ilike(search),
            )
        )

    if item_type:
        statement = statement.where(LearningItem.item_type == item_type)

    if learning_status:
        statement = statement.where(LearningItem.status == learning_status)

    statement = statement.offset(offset).limit(limit)
    items = db.scalars(statement).all()

    return [item_to_read(item) for item in items]


@app.get("/items/{item_id}", response_model=LearningItemRead)
def get_item(
    item_id: int,
    db: DbDep,
) -> LearningItemRead:
    """Fetch a single learning item by its ID."""
    item = db.get(LearningItem, item_id)

    if not item:
        raise HTTPException(status_code=404, detail="Learning item not found.")

    return item_to_read(item)


@app.patch("/items/{item_id}", response_model=LearningItemRead)
def update_item(
    item_id: int,
    payload: LearningItemUpdate,
    db: DbDep,
) -> LearningItemRead:
    """Apply a partial update to a learning item."""
    item = db.get(LearningItem, item_id)

    if not item:
        raise HTTPException(status_code=404, detail="Learning item not found.")

    changes = payload.model_dump(exclude_unset=True)

    if "examples" in changes:
        item.examples_json = json.dumps(changes.pop("examples"))

    if "tags" in changes:
        item.tags_json = json.dumps(changes.pop("tags"))

    for field_name, value in changes.items():
        setattr(item, field_name, value)

    db.commit()
    db.refresh(item)

    return item_to_read(item)


@app.delete("/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(
    item_id: int,
    db: DbDep,
) -> None:
    """Delete a learning item and its attempts."""
    item = db.get(LearningItem, item_id)

    if not item:
        raise HTTPException(status_code=404, detail="Learning item not found.")

    db.delete(item)
    db.commit()


@app.get("/today", response_model=TodayResponse)
def get_today(
    db: DbDep,
    limit: int = Query(default=3, ge=1, le=10),
) -> TodayResponse:
    """Return the daily review queue: the due items, soonest first."""
    now = utc_now()

    total_due = db.scalar(
        select(func.count())
        .select_from(LearningItem)
        .where(
            LearningItem.status != LearningStatus.archived,
            LearningItem.next_review_at <= now,
        )
    ) or 0

    statement = (
        select(LearningItem)
        .where(
            LearningItem.status != LearningStatus.archived,
            LearningItem.next_review_at <= now,
        )
        .order_by(
            LearningItem.next_review_at.asc(),
            LearningItem.strength.asc(),
            LearningItem.created_at.asc(),
        )
        .limit(limit)
    )

    items = db.scalars(statement).all()

    return TodayResponse(
        generated_at=now,
        total_due=total_due,
        items=[item_to_read(item) for item in items],
    )


@app.post(
    "/items/{item_id}/attempts",
    response_model=AttemptRead,
    status_code=status.HTTP_201_CREATED,
)
def create_attempt(
    item_id: int,
    payload: AttemptCreate,
    db: DbDep,
) -> AttemptRead:
    """Record a review attempt and update the item's scheduling state."""
    item = db.get(LearningItem, item_id)

    if not item:
        raise HTTPException(status_code=404, detail="Learning item not found.")

    attempt = Attempt(
        item_id=item.id,
        exercise_type=payload.exercise_type,
        response_text=payload.response_text,
        outcome=payload.outcome,
        used_target=payload.used_target,
        correct=payload.correct,
        appropriate=payload.appropriate,
        feedback_en=payload.feedback_en,
        error_note=payload.error_note,
    )

    update_item_after_attempt(
        item=item,
        outcome=payload.outcome,
        used_target=payload.used_target,
        correct=payload.correct,
        appropriate=payload.appropriate,
        error_note=payload.error_note,
    )

    db.add(attempt)
    db.commit()
    db.refresh(attempt)

    return attempt_to_read(attempt)


@app.get(
    "/items/{item_id}/attempts",
    response_model=list[AttemptRead],
)
def list_attempts(
    db: DbDep,
    item_id: int,
    limit: int = Query(default=30, ge=1, le=200),
) -> list[AttemptRead]:
    """List recent attempts for a learning item, newest first."""
    item = db.get(LearningItem, item_id)

    if not item:
        raise HTTPException(status_code=404, detail="Learning item not found.")

    statement = (
        select(Attempt)
        .where(Attempt.item_id == item_id)
        .order_by(Attempt.created_at.desc())
        .limit(limit)
    )

    attempts = db.scalars(statement).all()
    return [attempt_to_read(attempt) for attempt in attempts]
