"""Filter events into report windows — prefer event_date, fall back to created_at."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import EventRow
from indusradar.schemas import Evidence, EvidenceLevel, Event


def event_rows_in_window(
    session: Session,
    start: date,
    end: date,
    *,
    limit: int = 80,
) -> list[EventRow]:
    """Return EventRow whose event_date (else created_at) falls in [start, end]."""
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
    return [r for _, r in matched[:limit]]


def events_in_window(
    session: Session,
    start: date,
    end: date,
    *,
    limit: int = 80,
) -> list[Event]:
    """Return events whose event_date (else created_at) falls in [start, end]."""
    return [_row_to_event(r) for r in event_rows_in_window(session, start, end, limit=limit)]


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
    evidence = _coerce_evidence_list(r.evidence_json, fallback_level=r.evidence_level)
    topics = json.loads(r.topics_json or "[]")
    if r.primary_topic and r.primary_topic not in topics:
        topics = [r.primary_topic, *topics]
    return Event(
        event_id=r.event_id,
        title=r.title,
        summary=r.summary,
        event_date=r.event_date,
        topics=topics,
        entities=json.loads(r.entities_json or "[]"),
        direction=r.direction,
        impact_horizon=r.impact_horizon,
        evidence_level=_legacy_evidence_level(r.evidence_level or r.evidence_grade),
        evidence=evidence,
        open_questions=json.loads(r.open_questions_json or "[]"),
    )


def _legacy_evidence_level(raw: str | None) -> EvidenceLevel:
    text = (raw or "D").upper()
    mapped = {"E1": "A", "E2": "B", "E3": "C", "E4": "D", "E5": "E"}.get(text, text)
    if mapped in EvidenceLevel.__members__:
        return EvidenceLevel(mapped)
    return EvidenceLevel.D


def _coerce_evidence_list(raw_json: str | None, *, fallback_level: str | None) -> list[Evidence]:
    """Accept legacy Evidence schema or Phase-4 event_library document pointers."""
    try:
        items = json.loads(raw_json or "[]")
    except json.JSONDecodeError:
        return []
    if not isinstance(items, list):
        return []
    out: list[Evidence] = []
    level = _legacy_evidence_level(fallback_level)
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        if "evidence_id" in item and "level" in item:
            try:
                out.append(Evidence.model_validate(item))
                continue
            except Exception:  # noqa: BLE001
                pass
        # Phase-4 shape: {document_id, url, source_id, title, role}
        doc_id = str(item.get("document_id") or item.get("url") or f"doc-{i}")
        src = str(item.get("source_id") or "unknown")
        out.append(
            Evidence(
                evidence_id=f"EV-{doc_id[:12]}-{i}",
                level=level,
                source_id=src,
                url=item.get("url"),
                excerpt=item.get("title") or item.get("excerpt"),
            )
        )
    return out
