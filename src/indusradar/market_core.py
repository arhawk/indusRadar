"""Daily §2 market-core derived metrics — Python only, no invented numbers."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from statistics import median
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.config_loader import WatchlistConfig, load_watchlist
from indusradar.db.models import BoardSentimentRow, DailyMetricRow, MacroObservationRow
from indusradar.settings import Settings, get_settings

DATA_STATUS_AVAILABLE = "available"
DATA_STATUS_PARTIAL = "partial"
DATA_STATUS_UNAVAILABLE = "unavailable"
NORTH_AVAILABLE = "available"
NORTH_SUSPENDED = "suspended"
NORTH_MISSING = "missing"

# Single-bar preference only. yfinance + yahoo_chart = Yahoo 体系备用 (not cross-validation).
PROVIDER_PREF = [
    "baostock",
    "akshare",
    "yfinance",
    "yahoo_chart",  # Yahoo 体系备用
    "eastmoney_kline",
    "basket_equal_weight",
    "index_equal_weight_returns",
]


def compute_market_core_derived(
    session: Session,
    trade_date: date,
    *,
    settings: Settings | None = None,
    history_start: date | None = None,
) -> dict[str, int]:
    """Compute + persist AI sentiment and ensure AI index backfill through trade_date."""
    from indusradar.collectors.basket import build_equal_weight_return_indices
    from indusradar.persist import upsert_market_observations

    settings = settings or get_settings()
    watchlist = load_watchlist(settings.watchlist_path)
    n_sent = compute_ai_sentiment(session, trade_date, watchlist=watchlist)

    # Backfill AI equal-weight-return index from history_start..trade_date (inclusive).
    start = history_start or (trade_date.replace(day=1) if trade_date.day > 1 else trade_date)
    # Prefer a wider window so base-100 chain has prior sessions.
    if history_start is None:
        start = trade_date.fromordinal(max(trade_date.toordinal() - 40, date(2020, 1, 1).toordinal()))
    days: list[date] = []
    d = start
    while d <= trade_date:
        days.append(d)
        d = date.fromordinal(d.toordinal() + 1)
    rows = build_equal_weight_return_indices(session, days, watchlist)
    n_idx = upsert_market_observations(session, rows) if rows else 0
    session.flush()
    return {"sentiment": n_sent, "ai_index_rows": len(rows), "ai_index_written": n_idx}


def compute_ai_sentiment(
    session: Session,
    trade_date: date,
    *,
    watchlist: WatchlistConfig | None = None,
    settings: Settings | None = None,
) -> int:
    """Persist sample median / advance ratio / level. Never invent a full board reading."""
    settings = settings or get_settings()
    watchlist = watchlist or load_watchlist(settings.watchlist_path)
    cfg = watchlist.market_core.ai_sentiment
    symbols = list(cfg.symbols)
    sample_n = len(symbols)
    market = cfg.market
    strong_gt = float(cfg.thresholds.get("strong_gt", 1.0))
    weak_lt = float(cfg.thresholds.get("weak_lt", -1.0))
    min_valid = int(cfg.min_valid_n)

    constituent_rows: list[dict[str, Any]] = []
    pcts: list[float] = []
    for sym in symbols:
        m = session.scalar(
            select(DailyMetricRow).where(
                DailyMetricRow.symbol == sym,
                DailyMetricRow.market == market,
                DailyMetricRow.trade_date == trade_date,
            )
        )
        pct = m.pct_change_1d if m and m.pct_change_1d is not None else None
        status = (m.data_status if m else DATA_STATUS_UNAVAILABLE) or DATA_STATUS_UNAVAILABLE
        constituent_rows.append(
            {
                "symbol": sym,
                "pct_change_1d": pct,
                "data_status": status if pct is not None else DATA_STATUS_UNAVAILABLE,
                "source": (m.source or m.provider) if m else None,
            }
        )
        if pct is not None:
            pcts.append(float(pct))

    valid_n = len(pcts)
    now = datetime.now(timezone.utc)
    if valid_n == 0:
        data_status = DATA_STATUS_UNAVAILABLE
        level = None
        med = None
        advance_n = 0
        advance_ratio = None
    elif valid_n < min_valid:
        data_status = DATA_STATUS_PARTIAL
        med = float(median(pcts))
        advance_n = sum(1 for p in pcts if p > 0)
        advance_ratio = round(advance_n / valid_n, 4)
        level = _level_from_median(med, strong_gt, weak_lt)
    else:
        data_status = DATA_STATUS_AVAILABLE
        med = float(median(pcts))
        advance_n = sum(1 for p in pcts if p > 0)
        advance_ratio = round(advance_n / valid_n, 4)
        level = _level_from_median(med, strong_gt, weak_lt)

    existing = session.scalar(
        select(BoardSentimentRow).where(
            BoardSentimentRow.board_id == cfg.id,
            BoardSentimentRow.trade_date == trade_date,
        )
    )
    payload = {
        "board_id": cfg.id,
        "label": cfg.label,
        "trade_date": trade_date,
        "as_of": trade_date,
        "level": level,
        "median_pct": round(med, 4) if med is not None else None,
        "advance_ratio": advance_ratio,
        "sample_n": sample_n,
        "valid_n": valid_n,
        "advance_n": advance_n,
        "data_status": data_status,
        "constituents_json": json.dumps(constituent_rows, ensure_ascii=False),
        "thresholds_json": json.dumps(cfg.thresholds, ensure_ascii=False),
        "method": "median_heuristic",
        "source": "daily_metrics",
        "computed_at": now,
    }
    if existing:
        for k, v in payload.items():
            setattr(existing, k, v)
        written = 0
    else:
        session.add(BoardSentimentRow(**payload))
        written = 1
    session.flush()
    return written


def get_ai_sentiment(
    session: Session, trade_date: date, *, board_id: str = "ai_compute_sample"
) -> BoardSentimentRow | None:
    return session.scalar(
        select(BoardSentimentRow).where(
            BoardSentimentRow.board_id == board_id,
            BoardSentimentRow.trade_date == trade_date,
        )
    )


def northbound_snapshot(session: Session, trade_date: date) -> dict[str, Any]:
    """Turnover cards + net-buy disclosure status. Never derive net from turnover."""
    net = _macro_on(session, "HSGT_NORTH_NET", trade_date, providers=("eastmoney_hsgt",))
    north_deal = _macro_on(
        session, "HSGT_NORTH_DEAL_AMT", trade_date, providers=("eastmoney_hsgt",)
    )
    sh_deal = _macro_on(session, "HSGT_SH_DEAL_AMT", trade_date, providers=("eastmoney_hsgt",))
    sz_deal = _macro_on(session, "HSGT_SZ_DEAL_AMT", trade_date, providers=("eastmoney_hsgt",))

    if not any((net, north_deal, sh_deal, sz_deal)):
        return {
            "data_status": NORTH_MISSING,
            "net_status": NORTH_MISSING,
            "net_yi": None,
            "north_deal_yi": None,
            "sh_deal_yi": None,
            "sz_deal_yi": None,
            "disclosure": "missing",
            "provider": None,
            "as_of": trade_date.isoformat(),
        }

    if net is not None:
        net_status = NORTH_AVAILABLE
        net_yi = round(float(net.value) / 10_000.0, 4)
        disclosure = "available"
    else:
        # Official day-frequency net stopped ~2024-08; turnover may still exist.
        net_status = NORTH_SUSPENDED
        net_yi = None
        disclosure = "suspended"

    return {
        "data_status": DATA_STATUS_AVAILABLE,
        "net_status": net_status,
        "net_yi": net_yi,
        "north_deal_yi": _yi(north_deal),
        "sh_deal_yi": _yi(sh_deal),
        "sz_deal_yi": _yi(sz_deal),
        "disclosure": disclosure,
        "provider": (net or north_deal or sh_deal or sz_deal).provider,  # type: ignore[union-attr]
        "as_of": trade_date.isoformat(),
    }


def _level_from_median(med: float, strong_gt: float, weak_lt: float) -> str:
    if med > strong_gt:
        return "强"
    if med < weak_lt:
        return "弱"
    return "中"


def _yi(row: MacroObservationRow | None) -> float | None:
    if row is None:
        return None
    return round(float(row.value) / 10_000.0, 4)


def _macro_on(
    session: Session,
    series_id: str,
    trade_date: date,
    *,
    providers: tuple[str, ...] | None = None,
) -> MacroObservationRow | None:
    rows = list(
        session.scalars(
            select(MacroObservationRow)
            .where(
                MacroObservationRow.series_id == series_id,
                MacroObservationRow.observation_date == trade_date,
            )
            .order_by(MacroObservationRow.fetched_at.desc())
        ).all()
    )
    if providers:
        for pref in providers:
            for row in rows:
                if row.provider == pref:
                    return row
    return rows[0] if rows else None
