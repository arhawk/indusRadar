"""Minimal scheduled runner — one-shot pipeline suitable for cron."""

from __future__ import annotations

from datetime import date, timedelta

from indusradar.collectors.pipeline import run_collect
from indusradar.db.session import get_session, init_db
from indusradar.event_library import build_events_from_documents
from indusradar.industry_hard import compute_industry_hard
from indusradar.metrics import compute_daily_metrics
from indusradar.progress import ProgressFn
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
    collect: bool = True,
    rebuild_events: bool = True,
    on_progress: ProgressFn | None = None,
) -> dict:
    """Collect → metrics → event library → daily report.

    Soft-fails without Jev/LLM keys. Pass ``collect=False`` to regenerate a
    historical date from stored observations/documents.
    """
    settings = settings or get_settings()
    day = last_weekday(trade_date)
    start = day - timedelta(days=lookback_days)
    collect_report = None
    if collect:
        if on_progress:
            on_progress(
                "stage",
                "collect",
                detail=f"{start.isoformat()} → {day.isoformat()}",
            )
        collect_report = run_collect(
            start, day, settings=settings, on_progress=on_progress
        )
    init_db(settings)
    with get_session(settings) as session:
        if on_progress:
            on_progress("stage", "metrics", detail=day.isoformat())
        n_metrics = compute_daily_metrics(session, day)
        industry_hard = compute_industry_hard(session, day)

        event_build = None
        event_error = None
        if rebuild_events:
            if on_progress:
                on_progress("stage", "events", detail=day.isoformat())
            try:
                event_build = build_events_from_documents(
                    session,
                    day,
                    settings=settings,
                    lookback_days=min(lookback_days, 7),
                    run_gpt=use_llm,
                )
            except Exception as exc:  # noqa: BLE001 — never block daily on events
                event_error = str(exc)[:300]

        if on_progress:
            on_progress("stage", "report", detail=day.isoformat())
        report = build_daily_report(session, day, settings=settings, use_llm=use_llm)
        out_dir = REPO_ROOT / "output" / "daily"
        md, docx = write_daily_artifacts(report, out_dir)

    result: dict = {
        "trade_date": day.isoformat(),
        "metrics_written": n_metrics,
        "industry_hard": industry_hard,
        "report_id": report.report_id,
        "markdown": str(md),
        "docx": str(docx),
        "event_error": event_error,
        "collected": collect,
    }
    if collect_report is not None:
        result["collect"] = [
            {"name": r.name, "ok": r.ok, "count": r.count, "error": r.error}
            for r in collect_report.results
        ]
    if event_build is not None:
        result["events"] = {
            "clusters": event_build.clusters,
            "created": event_build.events_created,
            "updated": event_build.events_updated,
            "evidence_links": event_build.evidence_links,
            "gpt_ok": event_build.gpt_ok,
            "gpt_skipped": event_build.gpt_skipped,
            "gpt_not_configured": event_build.gpt_not_configured,
            "jev_not_configured": event_build.jev_not_configured,
            "event_ids": event_build.event_ids[:20],
        }
    else:
        result["events"] = 0
    if on_progress:
        on_progress("stage", "done", detail=f"{report.report_id} → {md}")
    return result


def run_weekly_pipeline(
    week_id: str | None = None,
    *,
    settings: Settings | None = None,
    use_llm: bool = True,
    recompute_metrics: bool = True,
) -> dict:
    """Weekly report from stored daily metrics/events — never re-collects market bars.

    Optionally recomputes ``daily_metrics`` for weekdays that already have
    ``market_observations`` (fill gaps without network collect).
    """
    from indusradar.reports.weekly import week_range

    settings = settings or get_settings()
    wid = week_id or week_id_for(last_weekday())
    start, end = week_range(wid)
    init_db(settings)
    metrics_days = 0
    with get_session(settings) as session:
        if recompute_metrics:
            day = start
            while day <= end:
                if day.weekday() < 5:
                    metrics_days += compute_daily_metrics(session, day)
                day += timedelta(days=1)
        report = build_weekly_report(session, wid, settings=settings, use_llm=use_llm)
        out_dir = REPO_ROOT / "output" / "weekly"
        md, docx = write_weekly_artifacts(report, out_dir)
    return {
        "week_id": wid,
        "report_id": report.report_id,
        "markdown": str(md),
        "docx": str(docx),
        "recollected": False,
        "metrics_rows_touched": metrics_days,
        "note": "Weekly reuses stored bars/events; no market re-collect",
    }


CRON_HINT = """# indusRadar schedule / calendar hints (architecture master §15)
# Timezone: Asia/Shanghai for the shell crontab clock.
# NO LaunchAgents / login items — use user crontab or a container cron only.
#
# Markets have independent calendars:
#   CN (A-share): Asia/Shanghai session; collect after CN close + buffer.
#   US: America/New_York session; US bars may still be partial at CN 18:30.
# Prefer run-daily after BOTH closes (or accept partial US and regenerate).
#
# --- example crontab (edit paths / buffers) ---
# Prefer make wrappers (or ./scripts/ir …). Same as: make daily / make regen / make weekly
# Daily pipeline weekdays 18:30 Asia/Shanghai
30 18 * * 1-5 cd ~/gh/indusRadar && make daily >> data/cron-daily.log 2>&1
# Optional late US refresh (weekdays 06:30 next calendar day Asia/Shanghai ≈ US evening)
30 6 * * 2-6 cd ~/gh/indusRadar && make regen >> data/cron-daily-us.log 2>&1
# Weekly Saturday 10:00 Asia/Shanghai (reuses stored bars/events; no market re-collect)
0 10 * * 6 cd ~/gh/indusRadar && make weekly >> data/cron-weekly.log 2>&1
#
# Config mirrors: config/sources.example.yaml → schedule.*
# Docs: docs/SCHEDULE.md
"""
