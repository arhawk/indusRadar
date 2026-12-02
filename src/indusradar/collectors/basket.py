"""Equal-weight basket series from stored constituent closes — no invented prices."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.config_loader import WatchlistConfig
from indusradar.db.models import MarketObservationRow
from indusradar.schemas import MarketObservation


def build_equal_weight_baskets(
    session: Session,
    trade_dates: list[date],
    config: WatchlistConfig,
) -> list[MarketObservation]:
    """Compute basket levels from already-stored non-mock constituent closes."""
    indices = [
        i
        for i in config.enabled_indices()
        if i.basket and (i.basket_method or "equal_weight") == "equal_weight" and not i.yahoo_ticker()
    ]
    if not indices or not trade_dates:
        return []

    fetched = datetime.now(timezone.utc)
    out: list[MarketObservation] = []
    for idx in indices:
        for day in trade_dates:
            closes: list[float] = []
            for sym in idx.basket:
                row = session.scalar(
                    select(MarketObservationRow)
                    .where(
                        MarketObservationRow.symbol == sym,
                        MarketObservationRow.market == idx.market,
                        MarketObservationRow.trade_date == day,
                        MarketObservationRow.is_mock.is_(False),
                        MarketObservationRow.close.is_not(None),
                    )
                    .order_by(MarketObservationRow.fetched_at.desc())
                )
                if row and row.close is not None:
                    closes.append(float(row.close))
            if len(closes) != len(idx.basket):
                # incomplete basket day — skip rather than invent
                continue
            level = sum(closes) / len(closes)
            # pct vs prior basket level if present
            prev = session.scalar(
                select(MarketObservationRow)
                .where(
                    MarketObservationRow.symbol == idx.id,
                    MarketObservationRow.market == idx.market,
                    MarketObservationRow.provider == "basket_equal_weight",
                    MarketObservationRow.trade_date < day,
                )
                .order_by(MarketObservationRow.trade_date.desc())
            )
            pct = None
            if prev and prev.close:
                pct = round((level - prev.close) / prev.close * 100, 4)
            out.append(
                MarketObservation(
                    symbol=idx.id,
                    display_name=idx.name,
                    market=idx.market,
                    trade_date=day,
                    timezone="Asia/Shanghai" if idx.market == "CN" else "America/New_York",
                    close=round(level, 4),
                    pct_change=pct,
                    currency="CNY" if idx.market == "CN" else "USD",
                    unit="basket_equal_weight",
                    provider="basket_equal_weight",
                    source_id="basket_equal_weight",
                    source_url=None,
                    fetched_at=fetched,
                    is_delayed=False,
                    is_partial=False,
                    is_mock=False,
                )
            )
    return out
