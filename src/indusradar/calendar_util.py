"""Per-market trade-date helpers — never assume CN and US share a calendar day."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import MarketObservationRow


def last_weekday(day: date | None = None) -> date:
    d = day or date.today()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def latest_trade_date(
    session: Session,
    market: str,
    *,
    as_of: date,
    lookback_days: int = 14,
) -> date | None:
    """Latest non-mock observation date for market on/before as_of."""
    start = as_of - timedelta(days=lookback_days)
    row = session.scalar(
        select(MarketObservationRow.trade_date)
        .where(
            MarketObservationRow.market == market,
            MarketObservationRow.is_mock.is_(False),
            MarketObservationRow.trade_date >= start,
            MarketObservationRow.trade_date <= as_of,
            MarketObservationRow.close.is_not(None),
        )
        .order_by(MarketObservationRow.trade_date.desc())
        .limit(1)
    )
    return row


def market_as_of_map(session: Session, as_of: date) -> dict[str, str | None]:
    us = latest_trade_date(session, "US", as_of=as_of)
    cn = latest_trade_date(session, "CN", as_of=as_of)
    return {
        "US": us.isoformat() if us else None,
        "CN": cn.isoformat() if cn else None,
        "request_as_of": as_of.isoformat(),
        "note": "US/CN dates are independent session closes; not the same natural day.",
    }
