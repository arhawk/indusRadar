"""Deterministic market metrics from stored observations — never invent prices."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import DailyMetricRow, MarketObservationRow
from indusradar.market_core import (
    DATA_STATUS_AVAILABLE,
    DATA_STATUS_PARTIAL,
    DATA_STATUS_UNAVAILABLE,
    compute_market_core_derived,
)
from indusradar.settings import Settings, get_settings

# Provider preference for a single displayed close — not cross-validation.
# yfinance + yahoo_chart are the same Yahoo family (Yahoo 体系备用 / redundancy only).
PROVIDER_PREF = [
    "baostock",
    "akshare",
    "yfinance",
    "yahoo_chart",  # Yahoo 体系备用 vs yfinance — not independent cross-check
    "eastmoney_kline",
    "basket_equal_weight",
    "index_equal_weight_returns",
]


def compute_daily_metrics(
    session: Session,
    trade_date: date,
    *,
    settings: Settings | None = None,
    history_start: date | None = None,
) -> int:
    """Compute bar metrics then market-core derived (AI sentiment + AI index)."""
    written = _compute_bar_metrics(session, trade_date)
    compute_market_core_derived(
        session, trade_date, settings=settings or get_settings(), history_start=history_start
    )
    # Refresh metrics for any newly written index bars on trade_date.
    written += _compute_bar_metrics(session, trade_date)
    return written


def _compute_bar_metrics(session: Session, trade_date: date) -> int:
    """Compute close / previous_close / return_1d / pct from non-mock bars."""
    rows_today = session.execute(
        select(MarketObservationRow.symbol, MarketObservationRow.market).where(
            MarketObservationRow.trade_date == trade_date,
            MarketObservationRow.is_mock.is_(False),
        )
    ).all()
    pairs = sorted({(s, m) for s, m in rows_today})
    written = 0
    now = datetime.now(timezone.utc)
    for symbol, market in pairs:
        rows = session.scalars(
            select(MarketObservationRow)
            .where(
                MarketObservationRow.symbol == symbol,
                MarketObservationRow.market == market,
                MarketObservationRow.is_mock.is_(False),
                MarketObservationRow.trade_date <= trade_date,
            )
            .order_by(MarketObservationRow.trade_date.desc())
            .limit(10)
        ).all()
        if not rows:
            continue

        def _rank(r: MarketObservationRow) -> tuple[int, int]:
            close_rank = 0 if r.close is not None else 1
            prov_rank = PROVIDER_PREF.index(r.provider) if r.provider in PROVIDER_PREF else 99
            return (close_rank, prov_rank)

        by_date: dict[date, MarketObservationRow] = {}
        for r in rows:
            existing = by_date.get(r.trade_date)
            if existing is None or _rank(r) < _rank(existing):
                by_date[r.trade_date] = r
        ordered = sorted(by_date.items(), key=lambda x: x[0], reverse=True)
        if ordered[0][0] != trade_date:
            continue
        today = ordered[0][1]
        previous_close = ordered[1][1].close if len(ordered) >= 2 else None
        return_1d = None
        pct_1d = today.pct_change
        if today.close is not None and previous_close:
            return_1d = round((today.close - previous_close) / previous_close, 6)
            if pct_1d is None:
                pct_1d = round(return_1d * 100, 4)
        elif pct_1d is not None:
            return_1d = round(float(pct_1d) / 100.0, 6)

        pct_5d = None
        if len(ordered) >= 5 and today.close and ordered[4][1].close:
            base = ordered[4][1].close
            if base:
                pct_5d = round((today.close - base) / base * 100, 4)

        if today.close is None:
            data_status = DATA_STATUS_UNAVAILABLE
        elif return_1d is None:
            data_status = DATA_STATUS_PARTIAL
        else:
            data_status = DATA_STATUS_AVAILABLE

        existing = session.scalar(
            select(DailyMetricRow).where(
                DailyMetricRow.symbol == symbol,
                DailyMetricRow.market == market,
                DailyMetricRow.trade_date == trade_date,
            )
        )
        fields = dict(
            close=today.close,
            previous_close=float(previous_close) if previous_close is not None else None,
            return_1d=return_1d,
            pct_change_1d=pct_1d,
            pct_change_5d=pct_5d,
            provider=today.provider,
            source=today.provider,
            is_partial=bool(today.is_partial) or data_status == DATA_STATUS_PARTIAL,
            data_status=data_status,
            fetched_at=today.fetched_at,
            computed_at=now,
        )
        if existing:
            for k, v in fields.items():
                setattr(existing, k, v)
        else:
            session.add(
                DailyMetricRow(
                    symbol=symbol,
                    market=market,
                    trade_date=trade_date,
                    **fields,
                )
            )
            written += 1
    session.flush()
    return written
