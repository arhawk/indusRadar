"""Filter events into report windows — prefer event_date, fall back to created_at."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import EventRow
from indusradar.schemas import Evidence, EvidenceLevel, Event


def events_in_window(
    session: Session,
    start: date,
    end: date,
    *,
    limit: int = 80,
) -> list[Event]:
    """Return events whose event_date (else created_at) falls in [start, end]."""
    start_dt = datetime.combine(start, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(end, time.max, tzinfo=timezone.utc)
    rows = session.scalars(
        select(EventRow).order_by(EventRow.created_at.desc()).limit(500)
    ).all()
    matched: list[tuple[datetime, EventRow]] = []
    for r in rows:
        when = r.event_date or r.created_at
        if when is None:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if start_dt <= when <= end_dt:
            matched.append((when, r))
    matched.sort(key=lambda x: x[0], reverse=True)
    return [_row_to_event(r) for _, r in matched[:limit]]


def classify_period_new(events: list[Event], window_start: date) -> tuple[list[Event], list[Event]]:
    """period_new vs older-in-window (rare); used for daily wording."""
    start_dt = datetime.combine(window_start, time.min, tzinfo=timezone.utc)
    period_new: list[Event] = []
    ongoing: list[Event] = []
    for e in events:
        when = e.event_date
        if when is None:
            period_new.append(e)
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if when >= start_dt:
            period_new.append(e)
        else:
            ongoing.append(e)
    return period_new, ongoing


def _row_to_event(r: EventRow) -> Event:
    evidence = [Evidence.model_validate(e) for e in json.loads(r.evidence_json or "[]")]
    return Event(
        event_id=r.event_id,
        title=r.title,
        summary=r.summary,
        event_date=r.event_date,
        topics=json.loads(r.topics_json or "[]"),
        entities=json.loads(r.entities_json or "[]"),
        direction=r.direction,
        impact_horizon=r.impact_horizon,
        evidence_level=EvidenceLevel(r.evidence_level),
        evidence=evidence,
        open_questions=json.loads(r.open_questions_json or "[]"),
    )
