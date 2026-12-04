"""Data-layer tests for daily market-core derived metrics + dated backfill."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select

from indusradar.collectors.basket import build_equal_weight_return_indices
from indusradar.config_loader import load_watchlist
from indusradar.db.models import BoardSentimentRow, DailyMetricRow, MacroObservationRow, MarketObservationRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.market_core import (
    DATA_STATUS_AVAILABLE,
    DATA_STATUS_UNAVAILABLE,
    NORTH_NOT_DISCLOSED,
    NORTH_SUSPENDED,
    compute_ai_sentiment,
    northbound_snapshot,
)
from indusradar.metrics import compute_daily_metrics
from indusradar.persist import upsert_market_observations
from indusradar.reports.market_core_viz import build_market_core_viz

ROOT = Path(__file__).resolve().parents[1]


def _add_bar(
    session,
    *,
    symbol: str,
    market: str,
    trade_date: date,
    close: float,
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


def test_ai_index_equal_weight_returns_chain_and_backfill(tmp_path):
    reset_engine_cache()
    url = f"sqlite+pysqlite:///{tmp_path / 'ai_idx.db'}"
    init_db(url=url)
    wl = load_watchlist(ROOT / "config" / "watchlist.yaml")
    d0 = date(2026, 12, 1)
    d1 = date(2026, 12, 2)
    d2 = date(2026, 12, 3)

    with get_session(url=url) as session:
        # Day0 closes (prev for d1)
        for sym, px in [("NVDA", 100.0), ("AMD", 100.0), ("AVGO", 100.0)]:
            _add_bar(session, symbol=sym, market="US", trade_date=d0, close=px)
        # Day1: +10%, +0%, +20% → R=10% → I=110
        for sym, px in [("NVDA", 110.0), ("AMD", 100.0), ("AVGO", 120.0)]:
            _add_bar(session, symbol=sym, market="US", trade_date=d1, close=px)
        # Day2: flat → R=0 → I=110
        for sym, px in [("NVDA", 110.0), ("AMD", 100.0), ("AVGO", 120.0)]:
            _add_bar(session, symbol=sym, market="US", trade_date=d2, close=px)
        session.flush()

        rows = build_equal_weight_return_indices(session, [d1, d2], wl)
        assert len(rows) == 2
        by_day = {r.trade_date: r for r in rows}
        assert by_day[d1].pct_change == 10.0
        assert abs(by_day[d1].close - 110.0) < 1e-6
        assert by_day[d2].pct_change == 0.0
        assert abs(by_day[d2].close - 110.0) < 1e-6
        upsert_market_observations(session, rows)

        # Incomplete day: drop AVGO on d2 rebuild → no bar for that day when only d2 requested
        # with missing prev path covered by skipping d when a constituent missing that day.
        session.add(
            MarketObservationRow(
                symbol="MSFT",
                display_name="MSFT",
                market="US",
                trade_date=d2,
                timezone="America/New_York",
                close=1.0,
                provider="yfinance",
                source_id="yfinance",
                fetched_at=datetime.now(timezone.utc),
                is_mock=False,
                is_partial=False,
                is_delayed=False,
            )
        )

    # Dated metrics backfill should persist previous_close / return_1d / sentiment / index metrics
    with get_session(url=url) as session:
        n = compute_daily_metrics(
            session, d2, history_start=d0
        )
        assert n >= 1
        nvda = session.scalar(
            select(DailyMetricRow).where(
                DailyMetricRow.symbol == "NVDA",
                DailyMetricRow.trade_date == d2,
            )
        )
        assert nvda is not None
        assert nvda.previous_close == 110.0
        assert nvda.return_1d == 0.0
        assert nvda.data_status == DATA_STATUS_AVAILABLE

        ai = session.scalar(
            select(MarketObservationRow).where(
                MarketObservationRow.symbol == "us_ai_compute",
                MarketObservationRow.trade_date == d2,
                MarketObservationRow.provider == "index_equal_weight_returns",
            )
        )
        assert ai is not None
        assert abs(float(ai.close) - 110.0) < 1e-6

        sent = session.scalar(
            select(BoardSentimentRow).where(
                BoardSentimentRow.board_id == "ai_compute_sample",
                BoardSentimentRow.trade_date == d2,
            )
        )
        assert sent is not None
        assert sent.valid_n >= 1

    reset_engine_cache()


def test_ai_sentiment_unavailable_when_no_returns(tmp_path):
    reset_engine_cache()
    url = f"sqlite+pysqlite:///{tmp_path / 'sent.db'}"
    init_db(url=url)
    wl = load_watchlist(ROOT / "config" / "watchlist.yaml")
    td = date(2026, 12, 3)
    with get_session(url=url) as session:
        written = compute_ai_sentiment(session, td, watchlist=wl)
        assert written == 1
        row = session.scalar(select(BoardSentimentRow).where(BoardSentimentRow.trade_date == td))
        assert row is not None
        assert row.data_status == DATA_STATUS_UNAVAILABLE
        assert row.level is None
        assert row.valid_n == 0
    reset_engine_cache()


def test_northbound_suspended_not_estimated(tmp_path):
    reset_engine_cache()
    url = f"sqlite+pysqlite:///{tmp_path / 'nb.db'}"
    init_db(url=url)
    td = date(2026, 12, 3)
    with get_session(url=url) as session:
        session.add(
            MacroObservationRow(
                series_id="HSGT_NORTH_DEAL_AMT",
                name="北向成交额",
                observation_date=td,
                value=200000.0,
                unit="万元",
                frequency="daily",
                provider="eastmoney_hsgt",
                source_id="eastmoney_hsgt",
                fetched_at=datetime.now(timezone.utc),
            )
        )
        session.flush()
        snap = northbound_snapshot(session, td)
        assert snap["net_status"] == NORTH_NOT_DISCLOSED
        assert snap["net_yi"] is None
        assert snap["north_deal_yi"] == 20.0
        assert snap["disclosure"] == NORTH_SUSPENDED
    reset_engine_cache()


def test_viz_binds_to_persisted_fields(tmp_path):
    reset_engine_cache()
    url = f"sqlite+pysqlite:///{tmp_path / 'viz.db'}"
    init_db(url=url)
    d0 = date(2026, 12, 2)
    d1 = date(2026, 12, 3)
    with get_session(url=url) as session:
        for day, n_close, a_close, v_close in [
            (d0, 100.0, 90.0, 200.0),
            (d1, 101.0, 100.0, 210.0),
        ]:
            _add_bar(session, symbol="nasdaq_composite", market="US", trade_date=day, close=n_close)
            _add_bar(session, symbol="NVDA", market="US", trade_date=day, close=v_close)
            for sym, px in [("AMD", a_close), ("AVGO", a_close), ("MSFT", a_close), ("AMZN", a_close), ("GOOGL", a_close), ("META", a_close)]:
                _add_bar(session, symbol=sym, market="US", trade_date=day, close=px)
        for sym, px in [
            ("cn_semiconductor", 1.0),
            ("cn_chip_etf", 1.0),
            ("sox", 1.0),
            ("us_semi_etf_smh", 1.0),
        ]:
            mkt = "CN" if sym.startswith("cn_") else "US"
            _add_bar(session, symbol=sym, market=mkt, trade_date=d0, close=px)
            _add_bar(session, symbol=sym, market=mkt, trade_date=d1, close=px * 1.01)
        for sym, px in [("300308", 10.0), ("300502", 20.0), ("002281", 30.0)]:
            _add_bar(session, symbol=sym, market="CN", trade_date=d0, close=px, provider="baostock")
            _add_bar(session, symbol=sym, market="CN", trade_date=d1, close=px * 1.02, provider="baostock")
        session.add(
            MarketObservationRow(
                symbol="cn_optical_module",
                display_name="光模块",
                market="CN",
                trade_date=d1,
                timezone="Asia/Shanghai",
                close=20.4,
                pct_change=2.0,
                provider="basket_equal_weight",
                source_id="basket_equal_weight",
                fetched_at=datetime.now(timezone.utc),
                is_mock=False,
                is_partial=False,
                is_delayed=False,
            )
        )
        session.add(
            MacroObservationRow(
                series_id="HSGT_NORTH_DEAL_AMT",
                name="北向成交额",
                observation_date=d1,
                value=100000.0,
                unit="万元",
                frequency="daily",
                provider="eastmoney_hsgt",
                source_id="eastmoney_hsgt",
                fetched_at=datetime.now(timezone.utc),
            )
        )
        session.flush()
        compute_daily_metrics(session, d1, history_start=d0)
        viz = build_market_core_viz(session, d1)
        regions = viz["regions"]
        assert regions["全球市场与核心标的"]["英伟达"]["prev_close"] == 200.0
        assert regions["AI算力板块情绪"]["data_status"] in {
            DATA_STATUS_AVAILABLE,
            "partial",
        }
        assert regions["自建产业指数"]["AI算力指数"]["level"] is not None
        assert regions["北向资金"]["net_status"] == NORTH_NOT_DISCLOSED
        assert regions["北向资金"]["disclosure"] == NORTH_SUSPENDED
        assert "ICE DXY" not in (regions["宏观指标"]["美元指数"].get("口径") or "proxy")
    reset_engine_cache()
