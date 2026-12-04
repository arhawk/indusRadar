"""Phase 1: unified quality fields, missing≠0, optical coverage, dated backfill."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select

from indusradar.backfill import backfill_history
from indusradar.collectors.basket import basket_day_coverage, build_equal_weight_baskets
from indusradar.config_loader import load_watchlist
from indusradar.db.models import DailyMetricRow, MarketObservationRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.market_quality import (
    DATA_STATUS_PARTIAL,
    DATA_STATUS_UNAVAILABLE,
    QUALITY_FIELDS,
    MarketBarMetric,
    bar_metric_from_row,
    safe_return_1d,
)
from indusradar.metrics import compute_daily_metrics, get_bar_metric
from indusradar.settings import Settings

ROOT = Path(__file__).resolve().parents[1]


def _add_bar(
    session,
    *,
    symbol: str,
    market: str,
    trade_date: date,
    close: float | None,
    provider: str = "yfinance",
) -> None:
    session.add(
        MarketObservationRow(
            symbol=symbol,
            display_name=symbol,
            market=market,
            trade_date=trade_date,
            timezone="America/New_York" if market == "US" else "Asia/Shanghai",
            close=close,
            pct_change=None,
            currency="USD" if market == "US" else "CNY",
            provider=provider,
            source_id=provider,
            fetched_at=datetime.now(timezone.utc),
            is_mock=False,
            is_partial=False,
            is_delayed=False,
        )
    )


def test_quality_fields_contract():
    assert set(QUALITY_FIELDS) == {
        "symbol",
        "trade_date",
        "close",
        "previous_close",
        "return_1d",
        "source",
        "fetched_at",
        "is_partial",
        "data_status",
    }
    assert all(f in MarketBarMetric.model_fields for f in QUALITY_FIELDS)


def test_safe_return_never_invents_zero_for_missing():
    assert safe_return_1d(None, 100.0) is None
    assert safe_return_1d(100.0, None) is None
    assert safe_return_1d(100.0, 0.0) is None
    assert safe_return_1d(110.0, 100.0) == 0.1
    # Genuine flat day is allowed (real 0 return).
    assert safe_return_1d(100.0, 100.0) == 0.0


def test_missing_close_not_stored_as_zero_return(tmp_path):
    reset_engine_cache()
    url = f"sqlite+pysqlite:///{tmp_path / 'miss.db'}"
    init_db(url=url)
    d0 = date(2026, 12, 1)
    d1 = date(2026, 12, 2)
    with get_session(url=url) as session:
        _add_bar(session, symbol="NVDA", market="US", trade_date=d0, close=100.0)
        # Explicit null close — must not become return_1d=0.
        _add_bar(session, symbol="NVDA", market="US", trade_date=d1, close=None)
        session.flush()
        compute_daily_metrics(session, d1, history_start=d0)
        metric = get_bar_metric(session, "NVDA", d1, market="US")
        assert metric is not None
        assert metric.close is None
        assert metric.return_1d is None
        assert metric.data_status == DATA_STATUS_UNAVAILABLE
        assert metric.previous_close == 100.0
        for field in QUALITY_FIELDS:
            assert hasattr(metric, field)
    reset_engine_cache()


def test_first_day_partial_without_fake_return(tmp_path):
    reset_engine_cache()
    url = f"sqlite+pysqlite:///{tmp_path / 'partial.db'}"
    init_db(url=url)
    d1 = date(2026, 12, 2)
    with get_session(url=url) as session:
        _add_bar(session, symbol="AMD", market="US", trade_date=d1, close=50.0)
        session.flush()
        compute_daily_metrics(session, d1)
        row = session.scalar(
            select(DailyMetricRow).where(
                DailyMetricRow.symbol == "AMD",
                DailyMetricRow.trade_date == d1,
            )
        )
        assert row is not None
        assert row.close == 50.0
        assert row.previous_close is None
        assert row.return_1d is None
        assert row.data_status == DATA_STATUS_PARTIAL
        assert row.is_partial is True
        view = bar_metric_from_row(row)
        assert view.return_1d is None
        assert view.data_status == DATA_STATUS_PARTIAL
    reset_engine_cache()


def test_optical_incomplete_coverage_skips_level(tmp_path):
    reset_engine_cache()
    url = f"sqlite+pysqlite:///{tmp_path / 'opt.db'}"
    init_db(url=url)
    wl = load_watchlist(ROOT / "config" / "watchlist.yaml")
    d1 = date(2026, 12, 3)
    with get_session(url=url) as session:
        # Only 2 of 3 optical constituents — must not invent basket level.
        _add_bar(session, symbol="300308", market="CN", trade_date=d1, close=10.0, provider="baostock")
        _add_bar(session, symbol="300502", market="CN", trade_date=d1, close=20.0, provider="baostock")
        session.flush()
        cov = basket_day_coverage(
            session,
            basket=["300308", "300502", "002281"],
            market="CN",
            day=d1,
        )
        assert cov["coverage"] == "partial"
        assert cov["valid_n"] == 2
        assert "002281" in cov["missing"]
        rows = build_equal_weight_baskets(session, [d1], wl)
        assert not any(r.symbol == "cn_optical_module" for r in rows)
    reset_engine_cache()


def test_dated_backfill_metrics_only(tmp_path):
    reset_engine_cache()
    db = tmp_path / "bf.db"
    url = f"sqlite+pysqlite:///{db}"
    settings = Settings(
        database_url=url,
        watchlist_path=str(ROOT / "config" / "watchlist.yaml"),
        sources_path=str(ROOT / "config" / "sources.example.yaml"),
    )
    init_db(settings)
    d0 = date(2026, 12, 1)
    d1 = date(2026, 12, 2)
    with get_session(settings) as session:
        for day, px in [(d0, 100.0), (d1, 105.0)]:
            for sym in ("NVDA", "AMD", "AVGO"):
                _add_bar(session, symbol=sym, market="US", trade_date=day, close=px)
        session.flush()

    result = backfill_history(d0, d1, settings=settings, collect=False)
    assert result["metrics_days"] == 2
    with get_session(settings) as session:
        nvda = get_bar_metric(session, "NVDA", d1, market="US")
        assert nvda is not None
        assert nvda.previous_close == 100.0
        assert nvda.return_1d == 0.05
        assert nvda.data_status == "available"
        ai = session.scalar(
            select(MarketObservationRow).where(
                MarketObservationRow.symbol == "us_ai_compute",
                MarketObservationRow.trade_date == d1,
                MarketObservationRow.provider == "index_equal_weight_returns",
            )
        )
        assert ai is not None
        assert ai.methodology_version is not None
        assert ai.constituent_coverage == 1.0
    reset_engine_cache()
