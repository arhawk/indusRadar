"""Daily §2 market-core derived metrics — Python only, no invented numbers."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from statistics import mean, median
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.config_loader import WatchlistConfig, load_watchlist
from indusradar.db.models import BoardSentimentRow, DailyMetricRow, MacroObservationRow
from indusradar.market_quality import (
    DATA_STATUS_AVAILABLE,
    DATA_STATUS_PARTIAL,
    DATA_STATUS_UNAVAILABLE,
    NORTH_AVAILABLE,
    NORTH_MISSING,
    NORTH_NOT_DISCLOSED,
    NORTH_SUSPENDED,
    PROVIDER_PREF,
)
from indusradar.settings import Settings, get_settings

# Re-export for callers / tests that import from market_core.
__all__ = [
    "DATA_STATUS_AVAILABLE",
    "DATA_STATUS_PARTIAL",
    "DATA_STATUS_UNAVAILABLE",
    "NORTH_AVAILABLE",
    "NORTH_SUSPENDED",
    "NORTH_MISSING",
    "NORTH_NOT_DISCLOSED",
    "PROVIDER_PREF",
    "compute_market_core_derived",
    "compute_ai_sentiment",
    "get_ai_sentiment",
    "northbound_snapshot",
]


def compute_market_core_derived(
    session: Session,
    trade_date: date,
    *,
    settings: Settings | None = None,
    history_start: date | None = None,
) -> dict[str, int]:
    """Compute + persist AI sentiment and ensure optical/AI index backfill through trade_date."""
    from indusradar.collectors.basket import (
        build_equal_weight_baskets,
        build_equal_weight_return_indices,
    )
    from indusradar.persist import upsert_market_observations

    settings = settings or get_settings()
    watchlist = load_watchlist(settings.watchlist_path)
    from indusradar.index_registry import (
        persist_market_core_calculated_metrics,
        sync_index_definitions,
    )

    # Keep §10.9 index_definitions in sync with YAML (idempotent).
    try:
        idx_sync = sync_index_definitions(session, settings=settings)
    except FileNotFoundError:
        idx_sync = {"created": 0, "updated": 0, "total": 0}

    n_sent = compute_ai_sentiment(session, trade_date, watchlist=watchlist)

    # Backfill optical basket + AI equal-weight-return index from history_start..trade_date.
    start = history_start or (trade_date.replace(day=1) if trade_date.day > 1 else trade_date)
    # Prefer a wider window so base-100 chain has prior sessions.
    if history_start is None:
        start = trade_date.fromordinal(max(trade_date.toordinal() - 40, date(2020, 1, 1).toordinal()))
    days: list[date] = []
    d = start
    while d <= trade_date:
        days.append(d)
        d = date.fromordinal(d.toordinal() + 1)

    optical_rows = build_equal_weight_baskets(session, days, watchlist)
    n_optical = upsert_market_observations(session, optical_rows) if optical_rows else 0
    ai_rows = build_equal_weight_return_indices(session, days, watchlist)
    n_idx = upsert_market_observations(session, ai_rows) if ai_rows else 0
    session.flush()
    n_calc = persist_market_core_calculated_metrics(session, trade_date)
    return {
        "sentiment": n_sent,
        "optical_index_rows": len(optical_rows),
        "optical_index_written": n_optical,
        "ai_index_rows": len(ai_rows),
        "ai_index_written": n_idx,
        "index_definitions_synced": idx_sync.get("total", 0),
        "calculated_metrics_written": n_calc,
    }


def compute_ai_sentiment(
    session: Session,
    trade_date: date,
    *,
    watchlist: WatchlistConfig | None = None,
    settings: Settings | None = None,
) -> int:
    """Persist sample median / advance-decline / mean / extremes. Never invent a full board reading."""
    settings = settings or get_settings()
    watchlist = watchlist or load_watchlist(settings.watchlist_path)
    cfg = watchlist.market_core.ai_sentiment
    symbols = list(cfg.symbols)
    sample_n = len(symbols)
    market = cfg.market
    strong_gt = float(cfg.thresholds.get("strong_gt", 1.0))
    weak_lt = float(cfg.thresholds.get("weak_lt", -1.0))
    extreme_abs = float(cfg.thresholds.get("extreme_abs_gt", 5.0))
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
        avg = None
        advance_n = 0
        decline_n = 0
        extreme_n = 0
        advance_ratio = None
        decline_ratio = None
    else:
        med = float(median(pcts))
        avg = float(mean(pcts))
        advance_n = sum(1 for p in pcts if p > 0)
        decline_n = sum(1 for p in pcts if p < 0)
        extreme_n = sum(1 for p in pcts if abs(p) > extreme_abs)
        advance_ratio = round(advance_n / valid_n, 4)
        decline_ratio = round(decline_n / valid_n, 4)
        level = _level_from_median(med, strong_gt, weak_lt)
        data_status = (
            DATA_STATUS_PARTIAL if valid_n < min_valid else DATA_STATUS_AVAILABLE
        )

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
        "mean_pct": round(avg, 4) if avg is not None else None,
        "advance_ratio": advance_ratio,
        "decline_ratio": decline_ratio,
        "sample_n": sample_n,
        "valid_n": valid_n,
        "advance_n": advance_n,
        "decline_n": decline_n,
        "extreme_n": extreme_n,
        "data_status": data_status,
        "constituents_json": json.dumps(constituent_rows, ensure_ascii=False),
        "thresholds_json": json.dumps(
            {**cfg.thresholds, "extreme_abs_gt": extreme_abs}, ensure_ascii=False
        ),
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
    """Turnover cards + net-buy disclosure status. Never derive net from turnover.

    net_status: available | NOT_DISCLOSED | missing
    disclosure: available | suspended | missing  (human-facing alias for NOT_DISCLOSED)
    """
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
        # Master: net_flow_status = NOT_DISCLOSED (suspended remains disclosure alias).
        net_status = NORTH_NOT_DISCLOSED
        net_yi = None
        disclosure = NORTH_SUSPENDED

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
