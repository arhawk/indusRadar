"""P0: event_date coerce + report window filters."""

from __future__ import annotations

from datetime import date, datetime, timezone

from indusradar.events import _coerce_event, _parse_optional_datetime
from indusradar.reports.event_window import classify_period_new, events_in_window
from indusradar.db.models import EventRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.schemas import EvidenceLevel


def test_parse_event_date_variants() -> None:
    assert _parse_optional_datetime("2026-12-01").date() == date(2026, 12, 1)
    assert _parse_optional_datetime("2026-12-01T12:00:00Z").year == 2026
    assert _parse_optional_datetime(None) is None
    assert _parse_optional_datetime("未知") is None


def test_coerce_keeps_event_date() -> None:
    ev = _coerce_event(
        {
            "event_id": "T1",
            "title": "t",
            "summary": "s",
            "event_date": "2026-11-28",
            "evidence_level": "C",
            "evidence": [],
        },
        0,
        [],
    )
    assert ev.event_date is not None
    assert ev.event_date.date() == date(2026, 11, 28)


def test_events_in_window_filters(tmp_path) -> None:
    reset_engine_cache()
    url = f"sqlite+pysqlite:///{tmp_path}/t.db"
    init_db(url=url)
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    with get_session(url=url) as session:
        session.add(
            EventRow(
                event_id="in",
                title="in window",
                summary="s",
                event_date=datetime(2026, 12, 1, tzinfo=timezone.utc),
                evidence_level="C",
                created_at=now,
            )
        )
        session.add(
            EventRow(
                event_id="out",
                title="old",
                summary="s",
                event_date=datetime(2026, 10, 1, tzinfo=timezone.utc),
                evidence_level="C",
                created_at=now,
            )
        )
    with get_session(url=url) as session:
        evs = events_in_window(session, date(2026, 11, 28), date(2026, 12, 1))
        ids = {e.event_id for e in evs}
        assert "in" in ids
        assert "out" not in ids
        period_new, _ = classify_period_new(evs, date(2026, 12, 1))
        assert any(e.event_id == "in" for e in period_new)
