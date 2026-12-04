"""Equal-weight basket / return-chain index series — no invented prices."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.config_loader import WatchlistConfig
from indusradar.db.models import MarketObservationRow
from indusradar.market_quality import (
    DATA_STATUS_AVAILABLE,
    DATA_STATUS_COMPLETE,
    DATA_STATUS_PARTIAL,
    INDEX_METHODOLOGY_VERSION,
    PROVIDER_PREF,
    coverage_status,
    coverage_to_data_status,
    safe_return_1d,
)
from indusradar.schemas import MarketObservation

# Constituent close pick order. yfinance + yahoo_chart = Yahoo 体系备用 (not cross-validation).
# Re-export shared pref (baostock…eastmoney_kline only for constituent closes).
CONSTITUENT_PROVIDER_PREF = [p for p in PROVIDER_PREF if p not in {
    "basket_equal_weight",
    "index_equal_weight_returns",
}]


def build_equal_weight_baskets(
    session: Session,
    trade_dates: list[date],
    config: WatchlistConfig,
) -> list[MarketObservation]:
    """Mean-of-closes baskets (optical). Incomplete day → no invented level (skip write).

    Coverage COMPLETE only when every constituent has a close; otherwise no bar
    (missing ≠ 0). Callers may inspect skipped days via coverage helpers.
    """
    indices = [
        i
        for i in config.enabled_indices()
        if i.basket
        and (i.basket_method or "equal_weight") == "equal_weight"
        and not i.yahoo_ticker()
    ]
    if not indices or not trade_dates:
        return []

    fetched = datetime.now(timezone.utc)
    out: list[MarketObservation] = []
    for idx in indices:
        total = len(idx.basket)
        for day in trade_dates:
            closes: list[float] = []
            for sym in idx.basket:
                row = _best_close(session, sym, idx.market, day)
                if row and row.close is not None:
                    closes.append(float(row.close))
            cov = coverage_status(len(closes), total)
            if cov != DATA_STATUS_COMPLETE:
                # Incomplete basket day — skip rather than invent / silent-drop as 0.
                continue
            level = sum(closes) / len(closes)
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
            prev_close = float(prev.close) if prev and prev.close is not None else None
            ret = safe_return_1d(level, prev_close)
            pct = round(ret * 100, 4) if ret is not None else None
            out.append(
                MarketObservation(
                    symbol=idx.id,
                    display_name=idx.name,
                    market=idx.market,
                    trade_date=day,
                    timezone="Asia/Shanghai" if idx.market == "CN" else "America/New_York",
                    close=round(level, 4),
                    previous_close=prev_close,
                    return_1d=ret,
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
                    data_status=DATA_STATUS_AVAILABLE if ret is not None else DATA_STATUS_PARTIAL,
                    constituent_coverage=1.0,
                    methodology_version=INDEX_METHODOLOGY_VERSION,
                )
            )
    return out


def build_equal_weight_return_indices(
    session: Session,
    trade_dates: list[date],
    config: WatchlistConfig,
) -> list[MarketObservation]:
    """R_t = mean(constituent daily returns); I_t = I_(t-1)*(1+R_t); base from config.

    Missing constituent close/prev_close → skip that day (incomplete), never guess returns.
    """
    indices = [
        i
        for i in config.enabled_indices()
        if i.basket and (i.basket_method or "") == "equal_weight_returns" and not i.yahoo_ticker()
    ]
    # Also accept market_core.ai_index if not duplicated in indices.
    ai = config.market_core.ai_index
    if ai.constituents and ai.method == "equal_weight_returns":
        if not any(i.id == ai.id for i in indices):
            from indusradar.config_loader import IndexConfig

            indices.append(
                IndexConfig(
                    id=ai.id,
                    name=ai.name,
                    market=ai.market,
                    enabled=True,
                    basket=list(ai.constituents),
                    basket_method="equal_weight_returns",
                    base_level=ai.base_level,
                    note=ai.note,
                )
            )
    if not indices or not trade_dates:
        return []

    fetched = datetime.now(timezone.utc)
    out: list[MarketObservation] = []
    for idx in indices:
        base = float(idx.base_level) if idx.base_level is not None else 100.0
        total = len(idx.basket)
        # Chronological for chain integrity.
        for day in sorted(trade_dates):
            rets: list[float] = []
            incomplete = False
            for sym in idx.basket:
                today = _best_close(session, sym, idx.market, day)
                if not today or today.close is None:
                    incomplete = True
                    break
                prev_close = _previous_close(session, sym, idx.market, day)
                ret = safe_return_1d(float(today.close), prev_close)
                if ret is None:
                    incomplete = True
                    break
                rets.append(ret)
            cov = coverage_status(0 if incomplete else len(rets), total)
            if incomplete or len(rets) != total or cov != DATA_STATUS_COMPLETE:
                continue
            r_t = sum(rets) / len(rets)
            prev_idx = session.scalar(
                select(MarketObservationRow)
                .where(
                    MarketObservationRow.symbol == idx.id,
                    MarketObservationRow.market == idx.market,
                    MarketObservationRow.provider == "index_equal_weight_returns",
                    MarketObservationRow.trade_date < day,
                )
                .order_by(MarketObservationRow.trade_date.desc())
            )
            # Also consider levels produced earlier in this same batch.
            prior_batch = [
                o for o in out if o.symbol == idx.id and o.market == idx.market and o.trade_date < day
            ]
            if prior_batch:
                prior_batch.sort(key=lambda o: o.trade_date)
                prev_level = float(prior_batch[-1].close)  # type: ignore[arg-type]
            elif prev_idx and prev_idx.close is not None:
                prev_level = float(prev_idx.close)
            else:
                # First complete session: start at base, apply today's return.
                prev_level = base
            level = round(prev_level * (1.0 + r_t), 6)
            pct = round(r_t * 100.0, 4)
            out.append(
                MarketObservation(
                    symbol=idx.id,
                    display_name=idx.name,
                    market=idx.market,
                    trade_date=day,
                    timezone="America/New_York" if idx.market == "US" else "Asia/Shanghai",
                    close=level,
                    previous_close=prev_level,
                    return_1d=round(r_t, 6),
                    pct_change=pct,
                    currency="USD" if idx.market == "US" else "CNY",
                    unit="index_equal_weight_returns",
                    provider="index_equal_weight_returns",
                    source_id="index_equal_weight_returns",
                    source_url=None,
                    fetched_at=fetched,
                    is_delayed=False,
                    is_partial=False,
                    is_mock=False,
                    data_status=DATA_STATUS_AVAILABLE,
                    constituent_coverage=1.0,
                    methodology_version=INDEX_METHODOLOGY_VERSION,
                )
            )
    return out


def basket_day_coverage(
    session: Session,
    *,
    basket: list[str],
    market: str,
    day: date,
) -> dict[str, object]:
    """Report COMPLETE/PARTIAL/UNAVAILABLE coverage without inventing a level."""
    total = len(basket)
    valid = 0
    missing: list[str] = []
    for sym in basket:
        row = _best_close(session, sym, market, day)
        if row and row.close is not None:
            valid += 1
        else:
            missing.append(sym)
    cov = coverage_status(valid, total)
    return {
        "coverage": cov,
        "data_status": coverage_to_data_status(cov),
        "valid_n": valid,
        "sample_n": total,
        "constituent_coverage": (valid / total) if total else 0.0,
        "missing": missing,
        "is_partial": cov == DATA_STATUS_PARTIAL or cov == "partial",
    }


def _best_close(
    session: Session, symbol: str, market: str, day: date
) -> MarketObservationRow | None:
    rows = list(
        session.scalars(
            select(MarketObservationRow).where(
                MarketObservationRow.symbol == symbol,
                MarketObservationRow.market == market,
                MarketObservationRow.trade_date == day,
                MarketObservationRow.is_mock.is_(False),
                MarketObservationRow.close.is_not(None),
            )
        ).all()
    )
    if not rows:
        return None

    def rank(r: MarketObservationRow) -> int:
        return (
            CONSTITUENT_PROVIDER_PREF.index(r.provider)
            if r.provider in CONSTITUENT_PROVIDER_PREF
            else 99
        )

    return sorted(rows, key=rank)[0]


def _previous_close(
    session: Session, symbol: str, market: str, day: date
) -> float | None:
    rows = list(
        session.scalars(
            select(MarketObservationRow)
            .where(
                MarketObservationRow.symbol == symbol,
                MarketObservationRow.market == market,
                MarketObservationRow.trade_date < day,
                MarketObservationRow.is_mock.is_(False),
                MarketObservationRow.close.is_not(None),
            )
            .order_by(MarketObservationRow.trade_date.desc())
            .limit(30)
        ).all()
    )
    if not rows:
        return None
    by_date: dict[date, MarketObservationRow] = {}
    for r in rows:
        existing = by_date.get(r.trade_date)

        def rank(row: MarketObservationRow) -> int:
            return (
                CONSTITUENT_PROVIDER_PREF.index(row.provider)
                if row.provider in CONSTITUENT_PROVIDER_PREF
                else 99
            )

        if existing is None or rank(r) < rank(existing):
            by_date[r.trade_date] = r
    latest = max(by_date)
    close = by_date[latest].close
    return float(close) if close is not None else None
