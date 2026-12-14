"""Viewer date → report matching (daily / Mon–Fri weekly gate)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from indusradar.reports.pdf import ReportArtifacts
from indusradar.viewer.report_picker import (
    find_daily,
    index_by_kind,
    resolve_weekly,
    week_friday,
    weekly_visible,
)


def _art(stem: str, kind: str) -> ReportArtifacts:
    return ReportArtifacts(
        stem=stem,
        kind=kind,
        directory=Path("/tmp"),
        md=None,
        docx=None,
        pdf=None,
    )


def test_index_and_find_daily() -> None:
    reports = [
        _art("daily-2026-12-04", "daily"),
        _art("daily-2026-12-01", "daily"),
        _art("weekly-2026-W49", "weekly"),
    ]
    daily, weekly = index_by_kind(reports)
    assert set(daily) == {date(2026, 12, 4), date(2026, 12, 1)}
    assert set(weekly) == {"2026-W49"}
    assert find_daily(daily, date(2026, 12, 4)).stem == "daily-2026-12-04"
    assert find_daily(daily, date(2026, 12, 3)) is None


def test_weekly_visible_only_from_friday() -> None:
    # 2026-W49: Mon 2026-11-30 … Fri 2026-12-04
    wid = "2026-W49"
    assert week_friday(wid) == date(2026, 12, 4)
    assert not weekly_visible(wid, as_of=date(2026, 12, 3))  # Thu
    assert weekly_visible(wid, as_of=date(2026, 12, 4))  # Fri
    assert weekly_visible(wid, as_of=date(2026, 12, 5))  # Sat


def test_resolve_weekly_hides_current_week_before_friday() -> None:
    weekly = {
        "2026-W48": _art("weekly-2026-W48", "weekly"),
        "2026-W49": _art("weekly-2026-W49", "weekly"),
    }
    # Wed in W49 → fall back to W48
    wid, art, note = resolve_weekly(
        weekly, date(2026, 12, 2), as_of=date(2026, 12, 2)
    )
    assert wid == "2026-W48"
    assert art is not None and art.stem == "weekly-2026-W48"
    assert note and "尚未到周五" in note and "2026-W48" in note


def test_resolve_weekly_shows_after_friday() -> None:
    weekly = {"2026-W49": _art("weekly-2026-W49", "weekly")}
    wid, art, note = resolve_weekly(
        weekly, date(2026, 12, 5), as_of=date(2026, 12, 5)
    )
    assert wid == "2026-W49"
    assert art is not None
    assert note is None
