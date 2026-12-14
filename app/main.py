"""FastAPI application exposing the English learning review API.

Routes cover creating and managing learning items, fetching the daily
review queue, and recording review attempts that update the item's
spaced-repetition state.
"""

import json
from datetime import UTC, date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.database import Base, engine, get_db
from app.drill_service import (
    DrillError,
    cancel_drill,
    effective_status,
    generate_drill,
    submit_response,
)
from app.item_intake import (
    ItemIntakeError,
    ItemNotEnglishError,
    prepare_item,
)
from app.llm.openai_compat import OpenAICompatibleClient
from app.llm.protocol import LLMClient, LLMConfigError, LLMError
from app.llm.speech import (
    NOT_CONFIGURED_DETAIL as SPEECH_NOT_CONFIGURED_DETAIL,
    SPEECH_CONTENT_TYPE,
    UNAVAILABLE_DETAIL as SPEECH_UNAVAILABLE_DETAIL,
    OpenAISpeechSynthesizer,
    SpeechConfigError,
    SpeechError,
    SpeechSynthesizer,
)
from app.llm.transcription import (
    NOT_CONFIGURED_DETAIL,
    UNAVAILABLE_DETAIL,
    OpenAITranscriber,
    Transcriber,
    TranscriptionConfigError,
    TranscriptionError,
    filename_for,
)
from app.migrations import ensure_learning_item_stage
from app.models import (
    Attempt,
    Drill,
    DrillStatus,
    LearningItem,
    LearningItemType,
    LearningStage,
    LearningStatus,
)
from app.reports import build_weekly_report, default_week_start
from app.schemas import (
    AttemptCreate,
    AttemptRead,
    DrillCreate,
    DrillEvaluationRead,
    DrillGrammarErrorRead,
    DrillRead,
    DrillResponseCreate,
    DrillResultRead,
    DrillTargetRead,
    DrillTargetUsageRead,
    DrillVocabularyFeedbackRead,
    LearningItemCreate,
    LearningItemRead,
    LearningItemUpdate,
    QuickItemCreate,
    SpeechCreate,
    TodayResponse,
    TranscriptRead,
    WeeklyReportRead,
)
from app.services import update_item_after_attempt

DbDep = Annotated[Session, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


@lru_cache(maxsize=1)
def _llm_client_singleton() -> LLMClient:
    """Build the shared LLM client once per process."""
    return OpenAICompatibleClient(get_settings())


def get_llm_client() -> LLMClient:
    """FastAPI dependency providing the configured LLM provider."""
    return _llm_client_singleton()


LlmDep = Annotated[LLMClient, Depends(get_llm_client)]


@lru_cache(maxsize=1)
def _transcriber_singleton() -> Transcriber:
    """Build the shared transcriber once per process."""
    return OpenAITranscriber(get_settings())


def get_transcriber() -> Transcriber:
    """FastAPI dependency providing the configured speech-to-text provider."""
    return _transcriber_singleton()


@lru_cache(maxsize=1)
def _speech_singleton() -> SpeechSynthesizer:
    """Build the shared speech synthesizer once per process."""
    return OpenAISpeechSynthesizer(get_settings())


def get_speech() -> SpeechSynthesizer:
    """FastAPI dependency providing the configured text-to-speech provider."""
    return _speech_singleton()


TranscriberDep = Annotated[Transcriber, Depends(get_transcriber)]
SpeechDep = Annotated[SpeechSynthesizer, Depends(get_speech)]

# Voice input limits. The browser caps recordings at two minutes; the server
# independently enforces a hard byte ceiling and an accepted-format allowlist.
TRANSCRIBE_MAX_BYTES = 5 * 1024 * 1024
_ALLOWED_AUDIO_TYPES = frozenset(
    {
        "audio/webm",
        "audio/ogg",
        "audio/mp4",
        "audio/m4a",
        "audio/x-m4a",
        "audio/wav",
        "audio/x-wav",
        "audio/mpeg",
        "audio/mp3",
    }
)
_TRANSCRIBE_TOO_LARGE = (
    "That recording is too long. Try a shorter one or type your answer."
)
_TRANSCRIBE_BAD_TYPE = (
    "That audio format is not supported. Type your answer instead."
)
_TRANSCRIBE_EMPTY = (
    "No speech was detected. Try again or type your answer."
)
_TRANSCRIBE_NOT_PENDING = (
    "This drill can no longer be answered. Start a new one."
)

# Intake transcription has no drill, so its guidance mentions the item box
# rather than an answer.
_TRANSCRIBE_INPUT_TOO_LARGE = (
    "That recording is too long. Try a shorter one or type the word or "
    "phrase."
)
_TRANSCRIBE_INPUT_BAD_TYPE = (
    "That audio format is not supported. Type the word or phrase instead."
)
_TRANSCRIBE_INPUT_EMPTY = (
    "No speech was detected. Try again or type the word or phrase."
)
_TRANSCRIBE_INPUT_NOT_CONFIGURED = (
    "Voice input is not configured. Type the word or phrase instead."
)
_TRANSCRIBE_INPUT_UNAVAILABLE = (
    "Voice input is not available right now. Type it instead."
)

_QUICK_ITEM_EMPTY = "Say or type a word or phrase first."
_SPEECH_EMPTY = "There is nothing to speak."

Base.metadata.create_all(bind=engine)
ensure_learning_item_stage(engine)

WEB_DIR = Path(__file__).resolve().parent / "web"

app = FastAPI(
    title="English Agent",
    version="0.3.0",
    description="Personal English learning memory and review API.",
)

app.mount(
    "/app/static",
    StaticFiles(directory=WEB_DIR / "static"),
    name="app-static",
)


@app.exception_handler(DrillError)
async def drill_error_handler(
    request: Request,
    exc: DrillError,
) -> JSONResponse:
    """Translate domain errors (not found, conflict, invalid state) to HTTP."""
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
    )


@app.exception_handler(LLMConfigError)
async def llm_config_error_handler(
    request: Request,
    exc: LLMConfigError,
) -> JSONResponse:
    """Report a missing or rejected LLM configuration as HTTP 503."""
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": str(exc)},
    )


@app.exception_handler(LLMError)
async def llm_error_handler(
    request: Request,
    exc: LLMError,
) -> JSONResponse:
    """Report unusable model output as HTTP 502 with a fixed message."""
    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={
            "detail": "The language model output could not be used. "
            "The failure was recorded for debugging; try again."
        },
    )


@app.exception_handler(TranscriptionConfigError)
async def transcription_config_error_handler(
    request: Request,
    exc: TranscriptionConfigError,
) -> JSONResponse:
    """Report unconfigured voice input as HTTP 503."""
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": NOT_CONFIGURED_DETAIL},
    )


@app.exception_handler(TranscriptionError)
async def transcription_error_handler(
    request: Request,
    exc: TranscriptionError,
) -> JSONResponse:
    """Report a transcription provider failure as HTTP 503."""
    # The provider's reply is intentionally discarded; only this fixed
    # English notice reaches the learner.
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": UNAVAILABLE_DETAIL},
    )


def utc_now() -> datetime:
    """Return the current time as an aware UTC datetime."""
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
        stage=item.stage,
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


def drill_evaluation_to_read(drill: Drill) -> DrillEvaluationRead | None:
    """Decode a stored evaluation, injecting the mode the server enforced."""
    if not drill.evaluation_json:
        return None

    data = json.loads(drill.evaluation_json)
    usage = data.get("target_usage") or {}

    return DrillEvaluationRead(
        overall_outcome=data["overall_outcome"],
        target_usage=DrillTargetUsageRead(
            used=bool(usage.get("used")),
            correct=bool(usage.get("correct")),
            appropriate=bool(usage.get("appropriate")),
            mode=drill.target_usage_mode,
        ),
        grammar_errors=[
            DrillGrammarErrorRead(**error)
            for error in data.get("grammar_errors", [])
        ],
        vocabulary_feedback=[
            DrillVocabularyFeedbackRead(**feedback)
            for feedback in data.get("vocabulary_feedback", [])
        ],
        feedback_to_user=data["feedback_to_user"],
        not_assessable_reason=data.get("not_assessable_reason"),
    )


def drill_to_read(drill: Drill) -> DrillRead:
    """Convert an ORM ``Drill`` to its API response schema.

    The status is the effective one, so an unanswered drill whose TTL has
    passed is reported as expired without requiring a background job.
    """
    item = drill.item
    return DrillRead(
        id=drill.id,
        status=effective_status(drill),
        exercise_type=drill.exercise_type,
        prompt_en=drill.prompt_en,
        instructions_en=drill.instructions_en,
        target_item_id=drill.target_item_id,
        target_item=DrillTargetRead(
            id=item.id,
            item_type=item.item_type,
            value=item.value,
            definition_en=item.definition_en,
        ),
        target_usage_mode=drill.target_usage_mode,
        response_text=drill.response_text,
        evaluation=drill_evaluation_to_read(drill),
        attempt_id=drill.attempt_id,
        error_note=drill.error_note,
        created_at=drill.created_at,
        answered_at=drill.answered_at,
        evaluated_at=drill.evaluated_at,
        expires_at=drill.expires_at,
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


@app.get("/app", include_in_schema=False)
def learner_app() -> FileResponse:
    """Serve the single-page learner UI for the one-thumb drill loop."""
    return FileResponse(WEB_DIR / "index.html", media_type="text/html")


@app.get("/app/report", include_in_schema=False)
def learner_report() -> FileResponse:
    """Serve the read-only weekly report page."""
    return FileResponse(WEB_DIR / "report.html", media_type="text/html")


@app.get("/app/items", include_in_schema=False)
def learner_items() -> FileResponse:
    """Serve the optional word-list and editing page."""
    return FileResponse(WEB_DIR / "items.html", media_type="text/html")


@app.get("/app/manifest.webmanifest", include_in_schema=False)
def learner_manifest() -> FileResponse:
    """Serve the web app manifest with an explicit JSON media type."""
    return FileResponse(
        WEB_DIR / "manifest.webmanifest",
        media_type="application/manifest+json",
    )


@app.get("/sw.js", include_in_schema=False)
def learner_service_worker() -> FileResponse:
    """Serve the service worker from the origin root.

    A root scope (``/``) controls the app shell at ``/app`` (which has no
    trailing slash) and also intercepts the root API reads, so the offline
    fallbacks apply everywhere. A narrower ``/app/`` scope would not match
    the bare ``/app`` URL.
    """
    return FileResponse(
        WEB_DIR / "sw.js",
        media_type="application/javascript",
    )


@app.get("/reports/weekly", response_model=WeeklyReportRead)
def weekly_report(
    db: DbDep,
    week_start: date | None = Query(default=None),
) -> WeeklyReportRead:
    """Summarize one week of attempt history, aggregated on read.

    ``week_start`` must be an ISO Monday; it defaults to the most recent
    completed ISO week. The window is ``[start, start + 7 days)`` in UTC.
    """
    if week_start is None:
        resolved = default_week_start()
    elif week_start.weekday() != 0:
        raise HTTPException(
            status_code=422,
            detail="week_start must be a Monday.",
        )
    else:
        resolved = week_start

    return build_weekly_report(db, resolved)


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
    value = payload.value.strip()
    if not value:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Item text cannot be empty.",
        )

    item = LearningItem(
        item_type=payload.item_type,
        value=value,
        definition_en=payload.definition_en,
        explanation_en=payload.explanation_en,
        pattern=payload.pattern,
        examples_json=json.dumps(payload.examples),
        tags_json=json.dumps(payload.tags),
        source=payload.source,
        source_note=payload.source_note,
        status=LearningStatus.new,
        stage=payload.stage,
        stage_successes=0,
        next_review_at=utc_now(),
    )

    db.add(item)
    db.commit()
    db.refresh(item)

    return item_to_read(item)


@app.post(
    "/items/quick",
    response_model=LearningItemRead,
    status_code=status.HTTP_201_CREATED,
)
def quick_add_item(
    payload: QuickItemCreate,
    db: DbDep,
    llm: LlmDep,
    settings: SettingsDep,
) -> LearningItemRead:
    """Prepare and create an item from free-form speech or text.

    The learner supplies only a word or phrase, optionally with context. The
    model extracts the item verbatim, classifies it and writes a short
    definition; the row is created only after that succeeds, so a model
    failure never stores a half-prepared item.
    """
    text = payload.text.strip()
    if not text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=_QUICK_ITEM_EMPTY,
        )

    try:
        prepared = prepare_item(llm=llm, settings=settings, text=text)
    except ItemNotEnglishError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=exc.detail,
        ) from exc
    except ItemIntakeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=exc.detail,
        ) from exc

    item = LearningItem(
        item_type=prepared.item_type,
        value=prepared.value,
        definition_en=prepared.definition_en,
        explanation_en=prepared.explanation_en,
        source="quick_add",
        source_note=prepared.context,
        status=LearningStatus.new,
        stage=LearningStage.guided,
        stage_successes=0,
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
    item_type: LearningItemType | None = None,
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

    for required in ("status", "source"):
        if required in changes and changes[required] is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"{required} cannot be null.",
            )

    if "value" in changes:
        new_value = changes["value"]
        if new_value is None or not new_value.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Item text cannot be empty.",
            )
        changes["value"] = new_value.strip()

    if "examples" in changes:
        item.examples_json = json.dumps(changes.pop("examples"))

    if "tags" in changes:
        item.tags_json = json.dumps(changes.pop("tags"))

    new_stage = changes.pop("stage", None)
    if new_stage is not None and new_stage != item.stage:
        item.stage = new_stage
        item.stage_successes = 0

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


@app.post("/drills", response_model=DrillRead)
def create_drill(
    payload: DrillCreate,
    db: DbDep,
    llm: LlmDep,
    settings: SettingsDep,
    response: Response,
) -> DrillRead:
    """Generate a drill for an explicit item or the next due item.

    Returns 201 for a new drill and 200 when an existing unanswered drill
    was reused.
    """
    result = generate_drill(
        db=db,
        llm=llm,
        settings=settings,
        item_id=payload.item_id,
        exercise_type=payload.exercise_type,
        target_usage_mode=payload.target_usage_mode,
        reuse_existing=payload.reuse_existing,
    )

    response.status_code = (
        status.HTTP_200_OK if result.reused else status.HTTP_201_CREATED
    )
    return drill_to_read(result.drill)


@app.get("/drills", response_model=list[DrillRead])
def list_drills(
    db: DbDep,
    drill_status: DrillStatus | None = Query(default=None, alias="status"),
    item_id: int | None = Query(default=None, ge=1),
    limit: int = Query(default=30, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[DrillRead]:
    """List drills, newest first, with optional filters for inspection."""
    statement = select(Drill).order_by(Drill.created_at.desc())

    if drill_status is not None:
        if drill_status == DrillStatus.generated:
            statement = statement.where(
                Drill.status == DrillStatus.generated,
                Drill.expires_at > utc_now(),
            )
        else:
            statement = statement.where(Drill.status == drill_status)

    if item_id is not None:
        statement = statement.where(Drill.target_item_id == item_id)

    statement = statement.offset(offset).limit(limit)
    drills = db.scalars(statement).all()
    return [drill_to_read(drill) for drill in drills]


@app.get("/drills/{drill_id}", response_model=DrillRead)
def get_drill(
    drill_id: int,
    db: DbDep,
) -> DrillRead:
    """Fetch a single drill by its ID."""
    drill = db.get(Drill, drill_id)

    if not drill:
        raise HTTPException(status_code=404, detail="Drill not found.")

    return drill_to_read(drill)


@app.post("/drills/{drill_id}/response", response_model=DrillResultRead)
def create_drill_response(
    drill_id: int,
    payload: DrillResponseCreate,
    db: DbDep,
    llm: LlmDep,
    settings: SettingsDep,
) -> DrillResultRead:
    """Submit a learner's text answer and record the evaluation."""
    drill = db.get(Drill, drill_id)

    if not drill:
        raise HTTPException(status_code=404, detail="Drill not found.")

    drill = submit_response(
        db=db,
        llm=llm,
        settings=settings,
        drill=drill,
        response_text=payload.response_text,
    )

    attempt = db.get(Attempt, drill.attempt_id)
    evaluation = drill_evaluation_to_read(drill)

    if attempt is None or evaluation is None:
        # Defensive: the service only returns evaluated drills.
        raise HTTPException(
            status_code=500,
            detail="The drill evaluation could not be loaded.",
        )

    return DrillResultRead(
        drill=drill_to_read(drill),
        evaluation=evaluation,
        attempt=attempt_to_read(attempt),
        item=item_to_read(drill.item),
    )


@app.post("/drills/{drill_id}/cancel", response_model=DrillRead)
def cancel_drill_endpoint(
    drill_id: int,
    db: DbDep,
) -> DrillRead:
    """Cancel an unanswered drill."""
    drill = db.get(Drill, drill_id)

    if not drill:
        raise HTTPException(status_code=404, detail="Drill not found.")

    drill = cancel_drill(db=db, drill=drill)
    return drill_to_read(drill)


def _audio_content_type(request: Request) -> str:
    """Return the media type without parameters (e.g. ``codecs=opus``)."""
    raw = request.headers.get("content-type", "")
    return raw.split(";", 1)[0].strip().lower()


async def _read_audio_body(
    request: Request,
    too_large_detail: str = _TRANSCRIBE_TOO_LARGE,
) -> bytes:
    """Read the raw upload, refusing anything above the byte ceiling.

    The declared length is checked first so an oversized body is rejected
    before it is buffered; the streaming check covers a missing or lying
    header. Audio is held in memory only and never written to disk.
    """
    declared = request.headers.get("content-length")
    if (
        declared is not None
        and declared.isdigit()
        and int(declared) > TRANSCRIBE_MAX_BYTES
    ):
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=too_large_detail,
        )

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > TRANSCRIBE_MAX_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=too_large_detail,
            )
        chunks.append(chunk)
    return b"".join(chunks)


@app.post("/drills/{drill_id}/transcribe", response_model=TranscriptRead)
async def transcribe_drill(
    drill_id: int,
    request: Request,
    db: DbDep,
    transcriber: TranscriberDep,
) -> TranscriptRead:
    """Transcribe a recorded answer without evaluating or storing it.

    The raw audio is the request body (see ``Content-Type``). The returned
    text is filled into the learner's answer box; submitting it is a separate
    call to ``POST /drills/{id}/response``. Nothing about the audio or the
    transcript is persisted here.
    """
    drill = db.get(Drill, drill_id)
    if not drill:
        raise HTTPException(status_code=404, detail="Drill not found.")

    if effective_status(drill) in {
        DrillStatus.expired,
        DrillStatus.failed,
        DrillStatus.cancelled,
        DrillStatus.evaluated,
    }:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_TRANSCRIBE_NOT_PENDING,
        )

    content_type = _audio_content_type(request)
    if content_type not in _ALLOWED_AUDIO_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=_TRANSCRIBE_BAD_TYPE,
        )

    audio = await _read_audio_body(request)
    if not audio:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=_TRANSCRIBE_BAD_TYPE,
        )

    text = await run_in_threadpool(
        transcriber.transcribe,
        audio=audio,
        filename=filename_for(content_type),
        content_type=content_type,
    )
    transcript = text.strip()
    if not transcript:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=_TRANSCRIBE_EMPTY,
        )

    return TranscriptRead(transcript=transcript)


@app.post("/transcribe", response_model=TranscriptRead)
async def transcribe_input(
    request: Request,
    transcriber: TranscriberDep,
) -> TranscriptRead:
    """Transcribe a short clip for item intake, without a drill.

    Same raw-body contract as the drill endpoint, but nothing is associated
    with a drill and nothing is persisted. The learner reviews the transcript
    in the intake box before anything is added.
    """
    content_type = _audio_content_type(request)
    if content_type not in _ALLOWED_AUDIO_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=_TRANSCRIBE_INPUT_BAD_TYPE,
        )

    audio = await _read_audio_body(
        request,
        too_large_detail=_TRANSCRIBE_INPUT_TOO_LARGE,
    )
    if not audio:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=_TRANSCRIBE_INPUT_BAD_TYPE,
        )

    try:
        text = await run_in_threadpool(
            transcriber.transcribe,
            audio=audio,
            filename=filename_for(content_type),
            content_type=content_type,
        )
    except TranscriptionConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_TRANSCRIBE_INPUT_NOT_CONFIGURED,
        ) from exc
    except TranscriptionError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=_TRANSCRIBE_INPUT_UNAVAILABLE,
        ) from exc

    transcript = text.strip()
    if not transcript:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=_TRANSCRIBE_INPUT_EMPTY,
        )

    return TranscriptRead(transcript=transcript)


@app.post("/speak")
def speak_text(
    payload: SpeechCreate,
    speech: SpeechDep,
    settings: SettingsDep,
) -> Response:
    """Speak a short English reply.

    Returns encoded audio (MP3). When speech output is not configured this
    reports 503 and the learner UI uses the browser's built-in voice instead.
    The text is never stored or logged. Every response advertises the
    configured playback speed so the client can apply it to server audio and
    to the browser voice alike.
    """
    text = payload.text.strip()
    if not text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=_SPEECH_EMPTY,
        )

    headers = _speech_headers(settings)

    try:
        audio = speech.synthesize(text=text)
    except SpeechConfigError:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": SPEECH_NOT_CONFIGURED_DETAIL},
            headers=headers,
        )
    except SpeechError:
        # The provider's reply is intentionally discarded; only this fixed
        # English notice reaches the learner, whose UI then uses the browser
        # voice at the configured speed.
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": SPEECH_UNAVAILABLE_DETAIL},
            headers=headers,
        )

    return Response(
        content=audio,
        media_type=SPEECH_CONTENT_TYPE,
        headers=headers,
    )


def _speech_headers(settings: Settings) -> dict[str, str]:
    """Response headers shared by successful and unavailable speech replies."""
    speed = settings.tts_speed if settings.tts_speed is not None else 1.0
    return {
        "Cache-Control": "no-store",
        "X-Speech-Speed": f"{speed:g}",
    }
