"""Date-based report selection for the Streamlit viewer (daily / weekly)."""

from __future__ import annotations

import re
from datetime import date, timedelta

from indusradar.reports.pdf import ReportArtifacts
from indusradar.reports.weekly import week_id_for, week_range

_DAILY_STEM = re.compile(r"^daily-(\d{4}-\d{2}-\d{2})$")
_WEEKLY_STEM = re.compile(r"^weekly-(\d{4}-W\d{2})$")


def parse_daily_date(stem: str) -> date | None:
    m = _DAILY_STEM.fullmatch(stem)
    return date.fromisoformat(m.group(1)) if m else None


def parse_weekly_id(stem: str) -> str | None:
    m = _WEEKLY_STEM.fullmatch(stem)
    return m.group(1) if m else None


def week_friday(week_id: str) -> date:
    """Friday of an ISO week (Mon–Fri trading-week node)."""
    monday, _ = week_range(week_id)
    return monday + timedelta(days=4)


def weekly_visible(week_id: str, *, as_of: date | None = None) -> bool:
    """Hide the current week's weekly report until Friday (inclusive)."""
    as_of = as_of or date.today()
    return as_of >= week_friday(week_id)


def index_by_kind(
    reports: list[ReportArtifacts],
) -> tuple[dict[date, ReportArtifacts], dict[str, ReportArtifacts]]:
    daily: dict[date, ReportArtifacts] = {}
    weekly: dict[str, ReportArtifacts] = {}
    for art in reports:
        if art.kind == "daily":
            d = parse_daily_date(art.stem)
            if d is not None:
                daily[d] = art
        elif art.kind == "weekly":
            wid = parse_weekly_id(art.stem)
            if wid is not None:
                weekly[wid] = art
    return daily, weekly


def find_daily(
    daily: dict[date, ReportArtifacts], day: date
) -> ReportArtifacts | None:
    return daily.get(day)


def resolve_weekly(
    weekly: dict[str, ReportArtifacts],
    day: date,
    *,
    as_of: date | None = None,
) -> tuple[str, ReportArtifacts | None, str | None]:
    """Map a calendar day → week_id + artifact.

    Returns ``(week_id, artifact_or_none, note)``.
    If the selected week's Friday has not arrived yet, fall back to the latest
    earlier week that has a file (or still return the current week_id with no
    artifact and a note).
    """
    as_of = as_of or date.today()
    wid = week_id_for(day)
    note: str | None = None

    if not weekly_visible(wid, as_of=as_of):
        note = (
            f"{wid} 尚未到周五（节点 {week_friday(wid).isoformat()}），"
            "当周周报暂不开放"
        )
        fallback = _latest_visible_week_with_file(weekly, before=wid, as_of=as_of)
        if fallback is not None:
            note += f"；已改看 {fallback}"
            return fallback, weekly.get(fallback), note
        return wid, None, note

    art = weekly.get(wid)
    if art is None:
        note = f"未找到周报文件 weekly-{wid}"
        fallback = _latest_visible_week_with_file(weekly, before=wid, as_of=as_of)
        if fallback is not None:
            note += f"；已改看 {fallback}"
            return fallback, weekly.get(fallback), note
    return wid, art, note


def _latest_visible_week_with_file(
    weekly: dict[str, ReportArtifacts],
    *,
    before: str,
    as_of: date,
) -> str | None:
    """Newest week_id strictly before ``before`` that is visible and on disk."""
    candidates = sorted(
        (
            wid
            for wid in weekly
            if wid < before and weekly_visible(wid, as_of=as_of)
        ),
        reverse=True,
    )
    return candidates[0] if candidates else None


def default_daily_date(daily: dict[date, ReportArtifacts]) -> date | None:
    """Prefer 2026-12-11 when that daily exists; else newest available."""
    if not daily:
        return None
    preferred = date(2026, 12, 11)
    if preferred in daily:
        return preferred
    return max(daily)


def default_weekly_pick_date(
    weekly: dict[str, ReportArtifacts], *, as_of: date | None = None
) -> date | None:
    """A Monday (or Friday) inside the latest visible week that has a file."""
    as_of = as_of or date.today()
    visible = sorted(
        (wid for wid in weekly if weekly_visible(wid, as_of=as_of)),
        reverse=True,
    )
    if not visible:
        return None
    monday, _ = week_range(visible[0])
    return monday


def daily_date_bounds(daily: dict[date, ReportArtifacts]) -> tuple[date, date] | None:
    if not daily:
        return None
    return min(daily), max(daily)


def weekly_date_bounds(
    weekly: dict[str, ReportArtifacts], *, as_of: date | None = None
) -> tuple[date, date] | None:
    """Min Monday … max Friday across visible weeks that have files."""
    as_of = as_of or date.today()
    visible = [wid for wid in weekly if weekly_visible(wid, as_of=as_of)]
    if not visible:
        return None
    starts = [week_range(w)[0] for w in visible]
    ends = [week_friday(w) for w in visible]
    return min(starts), max(ends)
