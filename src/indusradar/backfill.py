"""Dated history backfill — collect (optional) + metrics over a closed date range."""

from __future__ import annotations

from datetime import date
from typing import Any

from indusradar.collectors.pipeline import CollectReport, run_collect
from indusradar.db.session import get_session, init_db
from indusradar.metrics import compute_metrics_range
from indusradar.settings import Settings, get_settings


def backfill_history(
    start: date,
    end: date,
    *,
    settings: Settings | None = None,
    collect: bool = True,
    use_mock: bool = False,
) -> dict[str, Any]:
    """Backfill market history for [start, end] inclusive.

    1. Optionally run collectors over the window (reuses yahoo_chart / eastmoney_kline).
    2. Compute bar metrics + optical/AI indices + AI sentiment for each calendar day.

    Never invents missing closes as 0.
    """
    if end < start:
        raise ValueError(f"end {end} precedes start {start}")
    settings = settings or get_settings()
    init_db(settings)

    collect_report: CollectReport | None = None
    if collect:
        collect_report = run_collect(start, end, settings=settings, use_mock=use_mock)

    with get_session(settings) as session:
        metrics_summary = compute_metrics_range(session, start, end, settings=settings)

    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "collect": (
            [
                {
                    "name": r.name,
                    "ok": r.ok,
                    "count": r.count,
                    "written": r.written,
                    "error": r.error,
                }
                for r in collect_report.results
            ]
            if collect_report
            else None
        ),
        "collect_ok": collect_report.ok if collect_report else None,
        "metrics_days": metrics_summary["days"],
        "metrics_rows_written": metrics_summary["rows_written"],
    }
