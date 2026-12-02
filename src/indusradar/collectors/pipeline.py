"""Collect orchestrator — one source failure must not wipe others."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable

from indusradar.collectors.akshare_cn import AKShareCNCollector
from indusradar.collectors.baostock_cn import BaoStockCNCollector
from indusradar.collectors.fred_macro import FredMacroCollector
from indusradar.collectors.rss_news import RSSNewsCollector
from indusradar.collectors.yfinance_us import YFinanceUSCollector
from indusradar.config_loader import SourcesFile, WatchlistConfig, load_sources, load_watchlist
from indusradar.db.session import get_session, init_db
from indusradar.persist import (
    upsert_macro_observations,
    upsert_market_observations,
    upsert_news_documents,
)
from indusradar.schemas import MacroObservation, MarketObservation, NewsDocument
from indusradar.settings import Settings, get_settings


@dataclass
class CollectorResult:
    name: str
    ok: bool
    count: int = 0
    written: int = 0
    error: str | None = None


@dataclass
class CollectReport:
    start: date
    end: date
    results: list[CollectorResult] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return any(r.ok and r.count > 0 for r in self.results)


def run_collect(
    start: date,
    end: date,
    *,
    settings: Settings | None = None,
    use_mock: bool = False,
) -> CollectReport:
    settings = settings or get_settings()
    init_db(settings)
    watchlist = load_watchlist(settings.watchlist_path)
    sources = load_sources(settings.sources_path)
    report = CollectReport(start=start, end=end)

    if use_mock:
        from indusradar.collectors.mock import MockMarketCollector, MockNewsCollector

        _run_one(
            report,
            "mock_market",
            lambda: MockMarketCollector().collect(start, end, watchlist),
            lambda session, rows: upsert_market_observations(session, rows),
            settings,
        )
        _run_one(
            report,
            "mock_news",
            lambda: MockNewsCollector().collect(start, end, watchlist),
            lambda session, rows: upsert_news_documents(session, rows),
            settings,
        )
        return report

    enabled = {s.source_id: s for s in sources.sources if s.enabled}

    if "yfinance_us_daily" in enabled:
        _run_one(
            report,
            "yfinance_us_daily",
            lambda: YFinanceUSCollector().collect(start, end, watchlist),
            lambda session, rows: upsert_market_observations(session, rows),
            settings,
        )

    # Prefer AKShare; on failure fall back to BaoStock for CN.
    cn_done = False
    if "akshare_cn_daily" in enabled:
        before = len(report.results)
        _run_one(
            report,
            "akshare_cn_daily",
            lambda: AKShareCNCollector().collect(start, end, watchlist),
            lambda session, rows: upsert_market_observations(session, rows),
            settings,
        )
        last = report.results[-1] if len(report.results) > before else None
        cn_done = bool(last and last.ok and last.count > 0)

    if not cn_done and "baostock_cn_daily" in enabled:
        _run_one(
            report,
            "baostock_cn_daily",
            lambda: BaoStockCNCollector().collect(start, end, watchlist),
            lambda session, rows: upsert_market_observations(session, rows),
            settings,
        )

    if "fred_macro" in enabled:
        _run_one(
            report,
            "fred_macro",
            lambda: FredMacroCollector().collect(start, end, watchlist),
            lambda session, rows: upsert_macro_observations(session, rows),
            settings,
        )

    rss_enabled = any(
        s.enabled and s.base_url and (s.source_type == "rss" or s.access_method == "rss")
        for s in sources.sources
        if s.source_id != "mock_news"
    )
    if rss_enabled:
        _run_one(
            report,
            "rss_news",
            lambda: RSSNewsCollector(sources).collect(start, end, watchlist),
            lambda session, rows: upsert_news_documents(session, rows),
            settings,
        )

    return report


def _run_one(
    report: CollectReport,
    name: str,
    collect_fn: Callable[[], list[Any]],
    persist_fn: Callable,
    settings: Settings,
) -> None:
    try:
        rows = collect_fn()
        with get_session(settings) as session:
            written = persist_fn(session, rows)
        report.results.append(CollectorResult(name=name, ok=True, count=len(rows), written=written))
    except Exception as exc:  # noqa: BLE001 — isolate collector failures
        report.results.append(CollectorResult(name=name, ok=False, error=str(exc)[:300]))
