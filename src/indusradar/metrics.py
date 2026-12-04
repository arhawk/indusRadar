"""Deterministic market metrics from stored observations — never invent prices."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.market_quality import (
    DATA_STATUS_AVAILABLE,
    DATA_STATUS_PARTIAL,
    DATA_STATUS_UNAVAILABLE,
    PROVIDER_PREF,
    MarketBarMetric,
    bar_metric_from_row,
    safe_return_1d,
    status_for_bar,
)
from indusradar.db.models import DailyMetricRow, MarketObservationRow
from indusradar.settings import Settings, get_settings


def compute_daily_metrics(
    session: Session,
    trade_date: date,
    *,
    settings: Settings | None = None,
    history_start: date | None = None,
) -> int:
    """Compute bar metrics then market-core derived (AI sentiment + indices)."""
    from indusradar.market_core import compute_market_core_derived

    written = _compute_bar_metrics(session, trade_date)
    compute_market_core_derived(
        session, trade_date, settings=settings or get_settings(), history_start=history_start
    )
    # Refresh metrics for any newly written index bars on trade_date.
    written += _compute_bar_metrics(session, trade_date)
    return written


def compute_metrics_range(
    session: Session,
    start: date,
    end: date,
    *,
    settings: Settings | None = None,
) -> dict[str, int]:
    """Dated history backfill: metrics + derived for each calendar day in [start, end]."""
    settings = settings or get_settings()
    days_done = 0
    rows_written = 0
    d = start
    while d <= end:
        rows_written += compute_daily_metrics(
            session, d, settings=settings, history_start=start
        )
        days_done += 1
        d += timedelta(days=1)
    return {"days": days_done, "rows_written": rows_written}


def get_bar_metric(
    session: Session, symbol: str, trade_date: date, *, market: str | None = None
) -> MarketBarMetric | None:
    """Unified quality view for one symbol×date (Phase 1 contract)."""
    q = select(DailyMetricRow).where(
        DailyMetricRow.symbol == symbol,
        DailyMetricRow.trade_date == trade_date,
    )
    if market is not None:
        q = q.where(DailyMetricRow.market == market)
    row = session.scalar(q)
    if row is None:
        return None
    return bar_metric_from_row(row)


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
        prev_raw = ordered[1][1].close if len(ordered) >= 2 else None
        previous_close = float(prev_raw) if prev_raw is not None else None
        return_1d = safe_return_1d(today.close, previous_close)
        pct_1d = today.pct_change
        if return_1d is not None and pct_1d is None:
            pct_1d = round(return_1d * 100, 4)
        elif return_1d is None and pct_1d is not None:
            # Trust collector pct only when we cannot form a close/prev return.
            return_1d = round(float(pct_1d) / 100.0, 6)

        pct_5d = None
        if len(ordered) >= 5 and today.close is not None:
            base = ordered[4][1].close
            if base is not None and base != 0:
                pct_5d = round((float(today.close) - float(base)) / float(base) * 100, 4)

        data_status = status_for_bar(
            close=today.close,
            return_1d=return_1d,
            is_partial_source=bool(today.is_partial),
        )
        # Observation-level status (e.g. incomplete basket) wins when stricter.
        if today.data_status == DATA_STATUS_UNAVAILABLE:
            data_status = DATA_STATUS_UNAVAILABLE
        elif today.data_status == DATA_STATUS_PARTIAL and data_status == DATA_STATUS_AVAILABLE:
            data_status = DATA_STATUS_PARTIAL

        existing = session.scalar(
            select(DailyMetricRow).where(
                DailyMetricRow.symbol == symbol,
                DailyMetricRow.market == market,
                DailyMetricRow.trade_date == trade_date,
            )
        )
        fields = dict(
            close=today.close,
            previous_close=previous_close,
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
