"""Deterministic weekly report aggregation over Attempt history.

No language model is involved: every number is derived from persisted
``Attempt`` and ``Drill`` rows so that the same week always yields the same
report. The reporting period is a half-open UTC window,
``[start, start + 7 days)``. Timestamps in SQLite are stored as UTC wall
clock (the application always writes ``datetime.now(UTC)``), so aware-UTC
bind parameters compare correctly against them.
"""

import json
from collections import Counter
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Attempt,
    AttemptOutcome,
    Drill,
    LearningItem,
    LearningStage,
    LearningStatus,
)
from app.schemas import (
    WeeklyAttemptCountsRead,
    WeeklyAttentionItemRead,
    WeeklyDueForecastRead,
    WeeklyErrorPatternRead,
    WeeklyItemActivityRead,
    WeeklyPeriodRead,
    WeeklyReportRead,
    WeeklyTrendPointRead,
)
from app.services import current_stage

MAX_ERROR_PATTERNS = 10
MAX_ATTENTION_ITEMS = 10
MAX_ITEM_ACTIVITY = 20
TREND_WEEKS = 4

_STAGE_ORDER = (
    LearningStage.recognition,
    LearningStage.controlled,
    LearningStage.guided,
    LearningStage.spontaneous,
    LearningStage.delayed,
)


def utc_now() -> datetime:
    """Return the current time as an aware UTC datetime."""
    return datetime.now(UTC)


def default_week_start(reference: date | None = None) -> date:
    """Monday of the most recent completed ISO week.

    The current, still-running week is excluded, so on any day of this week
    the returned Monday starts the previous, fully finished week.
    """
    ref = reference or utc_now().date()
    return ref - timedelta(days=ref.weekday() + 7)


def week_bounds(week_start: date) -> tuple[datetime, datetime]:
    """Return the half-open ``[start, end)`` UTC bounds for a Monday."""
    start = datetime(
        week_start.year,
        week_start.month,
        week_start.day,
        tzinfo=UTC,
    )
    return start, start + timedelta(days=7)


def build_weekly_report(db: Session, week_start: date) -> WeeklyReportRead:
    """Aggregate one week of attempt history into a read-only report."""
    start, end = week_bounds(week_start)

    attempts = list(
        db.scalars(
            select(Attempt)
            .where(
                Attempt.created_at >= start,
                Attempt.created_at < end,
            )
            .order_by(Attempt.created_at.asc(), Attempt.id.asc())
        ).all()
    )

    counts = Counter(attempt.outcome for attempt in attempts)
    success = counts[AttemptOutcome.success]
    partial = counts[AttemptOutcome.partial_success]
    failure = counts[AttemptOutcome.failure]
    not_assessable = counts[AttemptOutcome.not_assessable]
    total = success + partial + failure + not_assessable

    assessable = success + partial + failure
    success_rate = round(success / assessable, 4) if assessable else None

    item_ids = {attempt.item_id for attempt in attempts}
    reviewed_items = (
        list(
            db.scalars(
                select(LearningItem).where(LearningItem.id.in_(item_ids))
            ).all()
        )
        if item_ids
        else []
    )

    items_by_stage = {stage.value: 0 for stage in _STAGE_ORDER}
    for item in reviewed_items:
        items_by_stage[current_stage(item).value] += 1

    error_patterns = _aggregate_error_patterns(db, attempts)
    attention = _items_needing_attention(db, attempts)
    item_activity = _item_activity(reviewed_items, attempts)
    trend = _four_week_trend(db, week_start)
    due_forecast = _next_week_due_forecast(db, week_start)

    return WeeklyReportRead(
        period=WeeklyPeriodRead(start=start, end=end, timezone="UTC"),
        attempts=WeeklyAttemptCountsRead(
            total=total,
            success=success,
            partial_success=partial,
            failure=failure,
            not_assessable=not_assessable,
        ),
        success_rate=success_rate,
        items_reviewed=len(item_ids),
        items_by_stage=items_by_stage,
        item_activity=item_activity,
        trend=trend,
        due_forecast=due_forecast,
        error_patterns=error_patterns,
        items_needing_attention=attention,
        message=_summary_message(total, len(item_ids)),
    )


def _item_activity(
    reviewed_items: list[LearningItem],
    attempts: list[Attempt],
) -> list[WeeklyItemActivityRead]:
    """Break the week's attempts down by item, most practised first."""
    items_by_id = {item.id: item for item in reviewed_items}
    counts: dict[int, Counter[AttemptOutcome]] = {}
    for attempt in attempts:
        if attempt.item_id not in items_by_id:
            continue
        counts.setdefault(attempt.item_id, Counter())[attempt.outcome] += 1

    entries = []
    for item_id, item_counts in counts.items():
        item = items_by_id[item_id]
        entries.append(
            WeeklyItemActivityRead(
                item_id=item_id,
                value=item.value,
                stage=current_stage(item),
                attempts=sum(item_counts.values()),
                success=item_counts[AttemptOutcome.success],
                partial_success=item_counts[AttemptOutcome.partial_success],
                failure=item_counts[AttemptOutcome.failure],
                not_assessable=item_counts[AttemptOutcome.not_assessable],
            )
        )

    entries.sort(
        key=lambda entry: (-entry.attempts, entry.value.lower(), entry.item_id)
    )
    return entries[:MAX_ITEM_ACTIVITY]


def _four_week_trend(db: Session, week_start: date) -> list[WeeklyTrendPointRead]:
    """Return the selected week and the three before it, oldest first."""
    first_start, _ = week_bounds(
        week_start - timedelta(weeks=TREND_WEEKS - 1)
    )
    _, end = week_bounds(week_start)

    attempts = list(
        db.scalars(
            select(Attempt).where(
                Attempt.created_at >= first_start,
                Attempt.created_at < end,
            )
        ).all()
    )

    totals = [0] * TREND_WEEKS
    successes = [0] * TREND_WEEKS
    assessable = [0] * TREND_WEEKS
    item_ids: list[set[int]] = [set() for _ in range(TREND_WEEKS)]

    for attempt in attempts:
        created = attempt.created_at
        if created.tzinfo is None:
            created = created.replace(tzinfo=UTC)
        index = (created - first_start).days // 7
        index = min(max(index, 0), TREND_WEEKS - 1)

        totals[index] += 1
        item_ids[index].add(attempt.item_id)
        if attempt.outcome == AttemptOutcome.success:
            successes[index] += 1
        if attempt.outcome != AttemptOutcome.not_assessable:
            assessable[index] += 1

    return [
        WeeklyTrendPointRead(
            period_start=first_start + timedelta(weeks=index),
            attempts=totals[index],
            success_rate=(
                round(successes[index] / assessable[index], 4)
                if assessable[index]
                else None
            ),
            items_reviewed=len(item_ids[index]),
        )
        for index in range(TREND_WEEKS)
    ]


def _next_week_due_forecast(
    db: Session,
    week_start: date,
) -> WeeklyDueForecastRead:
    """Count non-archived items due in the week after the reported one."""
    _, end = week_bounds(week_start)
    next_end = end + timedelta(days=7)

    items = list(
        db.scalars(
            select(LearningItem).where(
                LearningItem.status != LearningStatus.archived,
                LearningItem.next_review_at >= end,
                LearningItem.next_review_at < next_end,
            )
        ).all()
    )

    by_stage = {stage.value: 0 for stage in _STAGE_ORDER}
    for item in items:
        by_stage[current_stage(item).value] += 1

    return WeeklyDueForecastRead(total=len(items), by_stage=by_stage)


def _aggregate_error_patterns(
    db: Session,
    attempts: list[Attempt],
) -> list[WeeklyErrorPatternRead]:
    """Count normalized grammar corrections, most frequent first."""
    if not attempts:
        return []

    attempt_ids = [attempt.id for attempt in attempts]
    drills = list(
        db.scalars(
            select(Drill)
            .where(Drill.attempt_id.in_(attempt_ids))
            .order_by(Drill.id.asc())
        ).all()
    )
    drill_by_attempt = {
        drill.attempt_id: drill for drill in drills if drill.attempt_id
    }

    counts: Counter[tuple[str, str]] = Counter()
    display: dict[tuple[str, str], tuple[str, str]] = {}

    for attempt in attempts:
        pairs = _grammar_pairs(drill_by_attempt.get(attempt.id))
        if not pairs:
            pairs = _pairs_from_note(attempt.error_note)

        for original, correction in pairs:
            key = (original.lower(), correction.lower())
            counts[key] += 1
            display.setdefault(key, (original, correction))

    ordered = sorted(
        counts.items(),
        key=lambda entry: (-entry[1], entry[0][0], entry[0][1]),
    )[:MAX_ERROR_PATTERNS]

    return [
        WeeklyErrorPatternRead(
            original=display[key][0],
            correction=display[key][1],
            count=count,
        )
        for key, count in ordered
    ]


def _grammar_pairs(drill: Drill | None) -> list[tuple[str, str]]:
    """Read usable (original, correction) pairs from stored evaluation JSON."""
    if drill is None or not drill.evaluation_json:
        return []
    try:
        data = json.loads(drill.evaluation_json)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, dict):
        return []

    pairs: list[tuple[str, str]] = []
    for error in data.get("grammar_errors") or []:
        if not isinstance(error, dict):
            continue
        original = (error.get("original") or "").strip()
        correction = (error.get("correction") or "").strip()
        if original and correction:
            pairs.append((original, correction))
    return pairs


def _pairs_from_note(note: str | None) -> list[tuple[str, str]]:
    """Parse the stored ``original → correction`` error note, when present.

    Notes without the arrow carry no reliable correction, so they are
    ignored rather than guessed at.
    """
    if not note or "→" not in note:
        return []
    original, correction = note.split("→", 1)
    original = original.strip()
    correction = correction.strip()
    if not original or not correction:
        return []
    return [(original, correction)]


def _items_needing_attention(
    db: Session,
    attempts: list[Attempt],
) -> list[WeeklyAttentionItemRead]:
    """Surface items that failed this week or have a chronic failure count."""
    failures_in_window: Counter[int] = Counter(
        attempt.item_id
        for attempt in attempts
        if attempt.outcome == AttemptOutcome.failure
    )

    chronic_ids = set(
        db.scalars(
            select(LearningItem.id).where(
                LearningItem.status != LearningStatus.archived,
                LearningItem.failed_uses >= 2,
            )
        ).all()
    )

    candidate_ids = set(failures_in_window) | chronic_ids
    if not candidate_ids:
        return []

    items = [
        item
        for item in db.scalars(
            select(LearningItem).where(
                LearningItem.id.in_(candidate_ids),
                LearningItem.status != LearningStatus.archived,
            )
        ).all()
    ]

    entries = [
        WeeklyAttentionItemRead(
            item_id=item.id,
            value=item.value,
            stage=current_stage(item),
            failures_in_window=failures_in_window.get(item.id, 0),
            failed_uses=item.failed_uses,
            last_error=item.last_error,
        )
        for item in items
    ]

    entries.sort(
        key=lambda entry: (
            -entry.failures_in_window,
            -entry.failed_uses,
            entry.item_id,
        )
    )
    return entries[:MAX_ATTENTION_ITEMS]


def _summary_message(total: int, items_reviewed: int) -> str:
    """Build the one-line headline for the report."""
    if total == 0:
        return "No practice attempts were recorded this week."
    attempt_word = "attempt" if total == 1 else "attempts"
    item_word = "item" if items_reviewed == 1 else "items"
    return (
        f"{total} {attempt_word} across {items_reviewed} {item_word} this week."
    )
