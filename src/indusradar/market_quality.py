"""Unified market bar / metric quality contract — Missing ≠ 0."""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum

from pydantic import BaseModel, Field

from indusradar.db.models import DailyMetricRow

# Single-bar preference only. yfinance + yahoo_chart = Yahoo 体系备用 (not cross-validation).
PROVIDER_PREF: list[str] = [
    "baostock",
    "akshare",
    "yfinance",
    "yahoo_chart",  # Yahoo 体系备用
    "eastmoney_kline",
    "basket_equal_weight",
    "index_equal_weight_returns",
]

INDEX_METHODOLOGY_VERSION = "1.0"


class DataStatus(str, Enum):
    AVAILABLE = "available"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    # Index coverage vocabulary (master §6.2); map onto available/partial/unavailable in metrics.
    COMPLETE = "complete"


class NorthboundNetStatus(str, Enum):
    AVAILABLE = "available"
    SUSPENDED = "suspended"
    MISSING = "missing"
    NOT_DISCLOSED = "NOT_DISCLOSED"


DATA_STATUS_AVAILABLE = DataStatus.AVAILABLE.value
DATA_STATUS_PARTIAL = DataStatus.PARTIAL.value
DATA_STATUS_UNAVAILABLE = DataStatus.UNAVAILABLE.value
DATA_STATUS_COMPLETE = DataStatus.COMPLETE.value

NORTH_AVAILABLE = NorthboundNetStatus.AVAILABLE.value
NORTH_SUSPENDED = NorthboundNetStatus.SUSPENDED.value
NORTH_MISSING = NorthboundNetStatus.MISSING.value
NORTH_NOT_DISCLOSED = NorthboundNetStatus.NOT_DISCLOSED.value

QUALITY_FIELDS = (
    "symbol",
    "trade_date",
    "close",
    "previous_close",
    "return_1d",
    "source",
    "fetched_at",
    "is_partial",
    "data_status",
)


class MarketBarMetric(BaseModel):
    """Unified quality view for a single symbol×date bar (master §10.8 / Phase 1)."""

    symbol: str
    trade_date: date
    close: float | None = None
    previous_close: float | None = None
    return_1d: float | None = None
    source: str | None = None
    fetched_at: datetime | None = None
    is_partial: bool = False
    data_status: str = DATA_STATUS_UNAVAILABLE
    market: str | None = None
    provider: str | None = None
    pct_change_1d: float | None = None
    pct_change_5d: float | None = None
    computed_at: datetime | None = None
    extra: dict = Field(default_factory=dict)


def status_for_bar(
    *,
    close: float | None,
    return_1d: float | None,
    is_partial_source: bool = False,
) -> str:
    """Derive data_status. Never treat missing close/return as 0."""
    if close is None:
        return DATA_STATUS_UNAVAILABLE
    if return_1d is None or is_partial_source:
        return DATA_STATUS_PARTIAL
    return DATA_STATUS_AVAILABLE


def safe_return_1d(close: float | None, previous_close: float | None) -> float | None:
    """Decimal return; None when either side missing or prev is zero. Never invent 0."""
    if close is None or previous_close is None:
        return None
    if previous_close == 0:
        return None
    return round((close - previous_close) / previous_close, 6)


def coverage_status(valid_n: int, total_n: int) -> str:
    """Index/basket coverage: COMPLETE / PARTIAL / UNAVAILABLE (master §6.2)."""
    if total_n <= 0 or valid_n <= 0:
        return DATA_STATUS_UNAVAILABLE
    if valid_n >= total_n:
        return DATA_STATUS_COMPLETE
    return DATA_STATUS_PARTIAL


def coverage_to_data_status(coverage: str) -> str:
    if coverage == DATA_STATUS_COMPLETE:
        return DATA_STATUS_AVAILABLE
    if coverage == DATA_STATUS_PARTIAL:
        return DATA_STATUS_PARTIAL
    return DATA_STATUS_UNAVAILABLE


def bar_metric_from_row(row: DailyMetricRow) -> MarketBarMetric:
    return MarketBarMetric(
        symbol=row.symbol,
        trade_date=row.trade_date,
        close=row.close,
        previous_close=row.previous_close,
        return_1d=row.return_1d,
        source=row.source or row.provider,
        fetched_at=row.fetched_at,
        is_partial=bool(row.is_partial),
        data_status=row.data_status or DATA_STATUS_UNAVAILABLE,
        market=row.market,
        provider=row.provider,
        pct_change_1d=row.pct_change_1d,
        pct_change_5d=row.pct_change_5d,
        computed_at=row.computed_at,
    )


def assert_missing_not_zero(metric: MarketBarMetric) -> None:
    """Test/helper: unavailable/partial must not fake a 0 return when return is unknown."""
    if metric.close is None and metric.return_1d == 0.0:
        raise AssertionError("missing close must not invent return_1d=0")
    if metric.data_status == DATA_STATUS_UNAVAILABLE and metric.close == 0.0:
        # 0.0 close is allowed only if the source truly printed 0; callers must set status.
        pass
