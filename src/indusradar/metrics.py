"""Deterministic market metrics from stored observations — never invent prices."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import DailyMetricRow, MarketObservationRow


def compute_daily_metrics(session: Session, trade_date: date) -> int:
    """Compute 1d / ~5d pct change from non-mock bars preferring real providers."""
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
        # Prefer non-mock (already filtered). For same day, prefer a real close, then
        # known provider order (CN primary → US primary → close fallbacks → basket).
        pref = [
            "baostock",
            "akshare",
            "yfinance",
            "yahoo_chart",
            "eastmoney_kline",
            "basket_equal_weight",
        ]

        def _rank(r: MarketObservationRow) -> tuple[int, int]:
            close_rank = 0 if r.close is not None else 1
            prov_rank = pref.index(r.provider) if r.provider in pref else 99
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
        pct_1d = today.pct_change
        if pct_1d is None and len(ordered) >= 2 and today.close and ordered[1][1].close:
            prev = ordered[1][1].close
            if prev:
                pct_1d = round((today.close - prev) / prev * 100, 4)
        pct_5d = None
        if len(ordered) >= 5 and today.close and ordered[4][1].close:
            base = ordered[4][1].close
            if base:
                pct_5d = round((today.close - base) / base * 100, 4)

        existing = session.scalar(
            select(DailyMetricRow).where(
                DailyMetricRow.symbol == symbol,
                DailyMetricRow.market == market,
                DailyMetricRow.trade_date == trade_date,
            )
        )
        if existing:
            existing.close = today.close
            existing.pct_change_1d = pct_1d
            existing.pct_change_5d = pct_5d
            existing.provider = today.provider
            existing.computed_at = now
        else:
            session.add(
                DailyMetricRow(
                    symbol=symbol,
                    market=market,
                    trade_date=trade_date,
                    close=today.close,
                    pct_change_1d=pct_1d,
                    pct_change_5d=pct_5d,
                    provider=today.provider,
                    computed_at=now,
                )
            )
            written += 1
    session.flush()
    return written
