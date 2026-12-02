"""Minimal scheduled runner — one-shot pipeline suitable for cron."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from indusradar.collectors.pipeline import run_collect
from indusradar.db.session import get_session, init_db
from indusradar.events import extract_events_for_date
from indusradar.metrics import compute_daily_metrics
from indusradar.reports.daily import build_daily_report
from indusradar.reports.render import write_daily_artifacts, write_weekly_artifacts
from indusradar.reports.weekly import build_weekly_report, week_id_for
from indusradar.settings import REPO_ROOT, Settings, get_settings


def last_weekday(day: date | None = None) -> date:
    d = day or date.today()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def run_daily_pipeline(
    trade_date: date | None = None,
    *,
    settings: Settings | None = None,
    lookback_days: int = 7,
    use_llm: bool = True,
) -> dict:
    settings = settings or get_settings()
    day = last_weekday(trade_date)
    start = day - timedelta(days=lookback_days)
    collect = run_collect(start, day, settings=settings)
    init_db(settings)
    with get_session(settings) as session:
        n_metrics = compute_daily_metrics(session, day)
        events = []
        event_error = None
        if use_llm and settings.llm_configured:
            try:
                events = extract_events_for_date(session, day, settings=settings)
            except Exception as exc:  # noqa: BLE001
                event_error = str(exc)[:300]
        report = build_daily_report(session, day, settings=settings, use_llm=use_llm)
        out_dir = REPO_ROOT / "output" / "daily"
        md, docx = write_daily_artifacts(report, out_dir)
    return {
        "trade_date": day.isoformat(),
        "collect": [{"name": r.name, "ok": r.ok, "count": r.count, "error": r.error} for r in collect.results],
        "metrics_written": n_metrics,
        "events": len(events),
        "event_error": event_error,
        "report_id": report.report_id,
        "markdown": str(md),
        "docx": str(docx),
    }


def run_weekly_pipeline(
    week_id: str | None = None,
    *,
    settings: Settings | None = None,
    use_llm: bool = True,
) -> dict:
    settings = settings or get_settings()
    wid = week_id or week_id_for(last_weekday())
    init_db(settings)
    with get_session(settings) as session:
        report = build_weekly_report(session, wid, settings=settings, use_llm=use_llm)
        out_dir = REPO_ROOT / "output" / "weekly"
        md, docx = write_weekly_artifacts(report, out_dir)
    return {
        "week_id": wid,
        "report_id": report.report_id,
        "markdown": str(md),
        "docx": str(docx),
    }


CRON_HINT = """# Asia/Shanghai examples (edit times after your market close buffers)
# Daily pipeline weekdays 18:30
30 18 * * 1-5 cd ~/gh/indusRadar && . .venv/bin/activate && indusradar run-daily >> data/cron-daily.log 2>&1
# Weekly Saturday 10:00
0 10 * * 6 cd ~/gh/indusRadar && . .venv/bin/activate && indusradar run-weekly >> data/cron-weekly.log 2>&1
"""
