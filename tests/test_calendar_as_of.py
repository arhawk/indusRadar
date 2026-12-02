"""US/CN market_as_of independence."""

from __future__ import annotations

from datetime import date, datetime, timezone

from indusradar.calendar_util import latest_trade_date, market_as_of_map
from indusradar.db.models import MarketObservationRow
from indusradar.db.session import get_session, init_db, reset_engine_cache


def test_market_as_of_separate(tmp_path) -> None:
    reset_engine_cache()
    url = f"sqlite+pysqlite:///{tmp_path}/cal.db"
    init_db(url=url)
    fetched = datetime.now(timezone.utc)
    with get_session(url=url) as session:
        session.add(
            MarketObservationRow(
                symbol="NVDA",
                market="US",
                trade_date=date(2026, 12, 1),
                timezone="America/New_York",
                close=100.0,
                provider="yfinance",
                source_id="yfinance_us_daily",
                fetched_at=fetched,
                is_mock=False,
            )
        )
        session.add(
            MarketObservationRow(
                symbol="300308",
                market="CN",
                trade_date=date(2026, 11, 28),
                timezone="Asia/Shanghai",
                close=200.0,
                provider="baostock",
                source_id="baostock_cn_daily",
                fetched_at=fetched,
                is_mock=False,
            )
        )
    with get_session(url=url) as session:
        assert latest_trade_date(session, "US", as_of=date(2026, 12, 1)) == date(2026, 12, 1)
        assert latest_trade_date(session, "CN", as_of=date(2026, 12, 1)) == date(2026, 11, 28)
        m = market_as_of_map(session, date(2026, 12, 1))
        assert m["US"] == "2026-12-01"
        assert m["CN"] == "2026-11-28"
