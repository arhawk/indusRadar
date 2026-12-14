"""Collect orchestrator — one source failure must not wipe others."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Callable

from indusradar.collectors.akshare_cn import AKShareCNCollector
from indusradar.collectors.baostock_cn import BaoStockCNCollector
from indusradar.collectors.basket import (
    build_equal_weight_baskets,
    build_equal_weight_return_indices,
)
from indusradar.collectors.cninfo_announcements import CninfoAnnouncementsCollector
from indusradar.collectors.company_ir import CompanyIrCollector
from indusradar.collectors.eastmoney_hsgt import EastMoneyHSGTCollector
from indusradar.collectors.eastmoney_kline import EastMoneyKlineCollector
from indusradar.collectors.fred_macro import FredMacroCollector
from indusradar.collectors.official_policy import OfficialPolicyCollector
from indusradar.collectors.optical_quote import OpticalQuoteCollector
from indusradar.collectors.rss_news import RSSNewsCollector
from indusradar.collectors.sec_filings import DEFAULT_TICKERS, SecFilingsCollector
from indusradar.collectors.tender_ccgp import TenderCcgpCollector
from indusradar.collectors.yahoo_chart import YahooChartCollector
from indusradar.collectors.yfinance_macro import YFinanceMacroCollector
from indusradar.collectors.yfinance_us import YFinanceUSCollector
from indusradar.config_loader import load_sources, load_watchlist
from indusradar.db.session import get_session, init_db
from indusradar.optical_metrics.config import load_optical_metrics_config
from indusradar.persist import (
    persist_documents_with_dedupe,
    upsert_macro_observations,
    upsert_market_observations,
    upsert_source_health,
)
from indusradar.progress import ProgressFn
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


class _ProgressTracker:
    """Sequential collect step index for live CLI progress."""

    def __init__(self, on_progress: ProgressFn | None) -> None:
        self.on_progress = on_progress
        self.index = 0

    def start(self, name: str) -> int:
        self.index += 1
        if self.on_progress:
            self.on_progress("collect_start", name, index=self.index)
        return self.index

    def done(self, result: CollectorResult) -> None:
        if self.on_progress:
            self.on_progress(
                "collect_done",
                result.name,
                index=self.index,
                ok=result.ok,
                count=result.count,
                written=result.written,
                error=result.error,
            )


def run_collect(
    start: date,
    end: date,
    *,
    settings: Settings | None = None,
    use_mock: bool = False,
    on_progress: ProgressFn | None = None,
) -> CollectReport:
    settings = settings or get_settings()
    init_db(settings)
    watchlist = load_watchlist(settings.watchlist_path)
    sources = load_sources(settings.sources_path)
    report = CollectReport(start=start, end=end)
    progress = _ProgressTracker(on_progress)

    if use_mock:
        from indusradar.collectors.mock import MockMarketCollector, MockNewsCollector

        _run_one(
            report,
            "mock_market",
            lambda: MockMarketCollector().collect(start, end, watchlist),
            lambda session, rows: upsert_market_observations(session, rows),
            settings,
            progress,
        )
        _run_one(
            report,
            "mock_news",
            lambda: MockNewsCollector().collect(start, end, watchlist),
            lambda session, rows: persist_documents_with_dedupe(session, rows)["written"],
            settings,
            progress,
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
            progress,
        )

    # Close fallbacks when yfinance returns open-only / null-close stubs.
    # Each source only persists bars with a real close (never invents).
    # yahoo_chart = Yahoo 体系备用 (same Yahoo family as yfinance — redundancy only,
    # never document/UI-label as independent cross-validation).
    # eastmoney_kline = separate-vendor fallback.
    if "yahoo_chart_daily" in enabled:
        _run_one(
            report,
            "yahoo_chart_daily",
            lambda: YahooChartCollector().collect(start, end, watchlist),
            lambda session, rows: upsert_market_observations(session, rows),
            settings,
            progress,
        )
    if "eastmoney_kline_daily" in enabled:
        # Soft-fail fallback: circuit-opens on dead endpoint; never blocks pipeline.
        em = EastMoneyKlineCollector()

        def _em_collect() -> list[Any]:
            return em.collect(start, end, watchlist)

        _run_one(
            report,
            "eastmoney_kline_daily",
            _em_collect,
            lambda session, rows: upsert_market_observations(session, rows),
            settings,
            progress,
        )
        if em.last_skip_reason and report.results:
            last = report.results[-1]
            if last.name == "eastmoney_kline_daily" and not last.error:
                last.error = f"skipped:{em.last_skip_reason}"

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
            progress,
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
            progress,
        )

    # Equal-weight baskets from stored constituent closes (skip incomplete days).
    days = []
    d = start
    while d <= end:
        days.append(d)
        d += timedelta(days=1)

    def _basket():
        with get_session(settings) as session:
            rows = build_equal_weight_baskets(session, days, watchlist)
            written = upsert_market_observations(session, rows)
        return rows, written

    progress.start("basket_equal_weight")
    try:
        basket_rows, basket_written = _basket()
        result = CollectorResult(
            name="basket_equal_weight",
            ok=True,
            count=len(basket_rows),
            written=basket_written,
        )
    except Exception as exc:  # noqa: BLE001
        result = CollectorResult(name="basket_equal_weight", ok=False, error=str(exc)[:300])
    report.results.append(result)
    progress.done(result)

    # AI equal-weight-return index (and any other equal_weight_returns baskets).
    def _return_index():
        with get_session(settings) as session:
            rows = build_equal_weight_return_indices(session, days, watchlist)
            written = upsert_market_observations(session, rows)
        return rows, written

    progress.start("index_equal_weight_returns")
    try:
        idx_rows, idx_written = _return_index()
        result = CollectorResult(
            name="index_equal_weight_returns",
            ok=True,
            count=len(idx_rows),
            written=idx_written,
        )
    except Exception as exc:  # noqa: BLE001
        result = CollectorResult(
            name="index_equal_weight_returns", ok=False, error=str(exc)[:300]
        )
    report.results.append(result)
    progress.done(result)

    # Macro needs a wider calendar window (yields skip weekends / publish with lag).
    macro_start = end - timedelta(days=40)
    fred_ok = False
    if "fred_macro" in enabled:
        before = len(report.results)
        _run_one(
            report,
            "fred_macro",
            lambda: FredMacroCollector().collect(macro_start, end, watchlist),
            lambda session, rows: upsert_macro_observations(session, rows),
            settings,
            progress,
        )
        last = report.results[-1] if len(report.results) > before else None
        fred_ok = bool(last and last.ok and last.count > 0)
    # Yahoo proxies when enabled, or as fallback if FRED produced nothing.
    if "yfinance_macro_proxy" in enabled or not fred_ok:
        _run_one(
            report,
            "yfinance_macro_proxy",
            lambda: YFinanceMacroCollector().collect(macro_start, end, watchlist),
            lambda session, rows: upsert_macro_observations(session, rows),
            settings,
            progress,
        )

    # Northbound post-close summary (East Money history + kamt). Window = collect range.
    if "eastmoney_hsgt" in enabled:
        _run_one(
            report,
            "eastmoney_hsgt",
            lambda: EastMoneyHSGTCollector().collect(start, end, watchlist),
            lambda session, rows: upsert_macro_observations(session, rows),
            settings,
            progress,
        )

    rss_enabled = any(
        s.enabled and s.base_url and (s.source_type == "rss" or s.access_method == "rss")
        for s in sources.sources
        if s.source_id != "mock_news"
    )
    if rss_enabled:
        _run_news_with_health(
            report,
            "rss_news",
            lambda: RSSNewsCollector(sources).collect_with_health(start, end, watchlist),
            settings,
            progress,
        )

    # Official filings / policy / announcements / tenders — separate adapters.
    # Filings/policy need a wider window than daily market bars.
    policy_start = end - timedelta(days=90)
    if "sec_edgar" in enabled:
        optical_cfg = load_optical_metrics_config()
        capex_tickers = tuple(
            c.ticker.upper() for c in optical_cfg.capex.companies if c.ticker
        ) or ("MSFT", "AMZN", "GOOGL", "META")
        capex_start = end - timedelta(days=max(90, int(optical_cfg.capex.capex_lookback_days)))
        other_tickers = tuple(t for t in DEFAULT_TICKERS if t not in set(capex_tickers))
        # Non-CapEx tickers first; CapEx long window last so parent health item_count sticks.
        if other_tickers:
            _run_news_with_health(
                report,
                "sec_edgar_other",
                lambda: SecFilingsCollector(tickers=other_tickers).collect_with_health(
                    policy_start, end
                ),
                settings,
                progress,
            )
        # CapEx companies: ~6 quarters so YoY/QoQ priors can exist.
        _run_news_with_health(
            report,
            "sec_edgar",
            lambda: SecFilingsCollector(tickers=capex_tickers).collect_with_health(
                capex_start, end
            ),
            settings,
            progress,
        )
    if "company_ir" in enabled:
        _run_news_with_health(
            report,
            "company_ir",
            lambda: CompanyIrCollector().collect_with_health(policy_start, end),
            settings,
            progress,
        )
    if "optical_quote" in enabled:
        _run_news_with_health(
            report,
            "optical_quote",
            lambda: OpticalQuoteCollector().collect_with_health(policy_start, end),
            settings,
            progress,
        )
    if (
        "official_policy" in enabled
        or "federal_register_bis" in enabled
        or "bis_news_updates" in enabled
        or "miit_electronics_policy" in enabled
    ):
        _run_news_with_health(
            report,
            "official_policy",
            lambda: OfficialPolicyCollector().collect_with_health(policy_start, end),
            settings,
            progress,
        )
    if "cninfo_filings" in enabled:
        _run_news_with_health(
            report,
            "cninfo_filings",
            lambda: CninfoAnnouncementsCollector().collect_documents(
                policy_start, end, watchlist
            ),
            settings,
            progress,
        )
    if "ccgp_tenders" in enabled:
        _run_news_with_health(
            report,
            "ccgp_tenders",
            lambda: TenderCcgpCollector().collect_documents(policy_start, end, watchlist),
            settings,
            progress,
        )

    return report


def _run_news_with_health(
    report: CollectReport,
    name: str,
    collect_fn: Callable[[], tuple[list[Any], list[Any]]],
    settings: Settings,
    progress: _ProgressTracker | None = None,
) -> None:
    if progress:
        progress.start(name)
    try:
        docs, health = collect_fn()
        with get_session(settings) as session:
            summary = persist_documents_with_dedupe(session, docs)
            upsert_source_health(session, health)
            written = int(summary["written"])
        result = CollectorResult(name=name, ok=True, count=len(docs), written=written)
    except Exception as exc:  # noqa: BLE001
        result = CollectorResult(name=name, ok=False, error=str(exc)[:300])
    report.results.append(result)
    if progress:
        progress.done(result)


def _run_one(
    report: CollectReport,
    name: str,
    collect_fn: Callable[[], list[Any]],
    persist_fn: Callable,
    settings: Settings,
    progress: _ProgressTracker | None = None,
) -> None:
    if progress:
        progress.start(name)
    try:
        rows = collect_fn()
        with get_session(settings) as session:
            written = persist_fn(session, rows)
        result = CollectorResult(name=name, ok=True, count=len(rows), written=written)
    except Exception as exc:  # noqa: BLE001 — isolate collector failures
        result = CollectorResult(name=name, ok=False, error=str(exc)[:300])
    report.results.append(result)
    if progress:
        progress.done(result)
