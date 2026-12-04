"""Yahoo chart v8 — Yahoo 体系备用 close fill when yfinance bars are stubs.

Same Yahoo Finance family as yfinance (redundancy / 体系备用 only — never treat as
independent cross-validation). Uses query1 chart JSON (not the yfinance SDK).
When a daily bar's close is null but meta.regularMarketTime falls on that
exchange-local day, uses regularMarketPrice as the session close. Never invents
prices: skips symbols/days with no usable close.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from indusradar.collectors.base import Collector
from indusradar.config_loader import IndexConfig, WatchlistConfig
from indusradar.schemas import MarketObservation

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
UA = {
    "User-Agent": "Mozilla/5.0 (compatible; indusRadar/0.1; +local-research)",
    "Accept": "application/json",
}


class YahooChartCollector(Collector[MarketObservation]):
    source_id = "yahoo_chart_daily"

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[MarketObservation]:
        fetched = datetime.now(timezone.utc)
        out: list[MarketObservation] = []
        # Pad range so previous closes exist for pct_change when needed.
        period1 = int(
            datetime.combine(start - timedelta(days=7), datetime.min.time(), tzinfo=timezone.utc).timestamp()
        )
        period2 = int(
            datetime.combine(end + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc).timestamp()
        )

        with httpx.Client(timeout=45.0, follow_redirects=True, headers=UA) as client:
            for eq in config.enabled_equities():
                if eq.market != "US":
                    continue
                out.extend(
                    _chart_to_obs(
                        client,
                        yahoo_symbol=eq.symbol,
                        display_symbol=eq.symbol,
                        display_name=eq.name,
                        market="US",
                        timezone_name="America/New_York",
                        currency="USD",
                        unit="share",
                        start=start,
                        end=end,
                        period1=period1,
                        period2=period2,
                        fetched=fetched,
                        source_id=self.source_id,
                    )
                )

            for idx in config.enabled_indices():
                yahoo = idx.yahoo_ticker()
                if not yahoo:
                    continue
                tz = "America/New_York" if idx.market == "US" else "Asia/Shanghai"
                currency = "USD" if idx.market == "US" else "CNY"
                unit = _unit_for_index(idx, yahoo)
                out.extend(
                    _chart_to_obs(
                        client,
                        yahoo_symbol=yahoo,
                        display_symbol=idx.id,
                        display_name=idx.name,
                        market=idx.market,
                        timezone_name=tz,
                        currency=currency,
                        unit=unit,
                        start=start,
                        end=end,
                        period1=period1,
                        period2=period2,
                        fetched=fetched,
                        source_id=self.source_id,
                    )
                )
        return out


def _unit_for_index(idx: IndexConfig, yahoo: str) -> str:
    if yahoo.startswith("^"):
        return "index"
    if idx.market == "CN" or yahoo.endswith((".SS", ".SZ")):
        return "etf_share"
    return "etf_share"


def _chart_to_obs(
    client: httpx.Client,
    *,
    yahoo_symbol: str,
    display_symbol: str,
    display_name: str | None,
    market: str,
    timezone_name: str,
    currency: str,
    unit: str,
    start: date,
    end: date,
    period1: int,
    period2: int,
    fetched: datetime,
    source_id: str,
) -> list[MarketObservation]:
    url = CHART_URL.format(symbol=yahoo_symbol)
    try:
        resp = client.get(
            url,
            params={
                "period1": period1,
                "period2": period2,
                "interval": "1d",
                "includePrePost": "false",
                "events": "div,splits",
            },
        )
        resp.raise_for_status()
        payload = resp.json()
    except Exception:
        return []

    result = ((payload.get("chart") or {}).get("result") or [None])[0]
    if not result:
        return []

    meta = result.get("meta") or {}
    timestamps = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0] or {}
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    volumes = quote.get("volume") or []

    tz = ZoneInfo(timezone_name)
    by_day: dict[date, dict[str, float | None]] = {}
    for i, ts in enumerate(timestamps):
        trade_day = datetime.fromtimestamp(int(ts), tz=tz).date()
        if trade_day < start or trade_day > end:
            # Keep prior day outside window for pct_change only.
            pass
        close = _num(closes[i] if i < len(closes) else None)
        by_day[trade_day] = {
            "open": _num(opens[i] if i < len(opens) else None),
            "high": _num(highs[i] if i < len(highs) else None),
            "low": _num(lows[i] if i < len(lows) else None),
            "close": close,
            "volume": _num(volumes[i] if i < len(volumes) else None),
        }

    # Latest-session meta fill when chart bar close is null (yfinance stub pattern).
    rmt = meta.get("regularMarketTime")
    rmp = _num(meta.get("regularMarketPrice"))
    if rmt is not None and rmp is not None:
        session_day = datetime.fromtimestamp(int(rmt), tz=tz).date()
        if start <= session_day <= end:
            row = by_day.get(session_day) or {
                "open": None,
                "high": None,
                "low": None,
                "close": None,
                "volume": None,
            }
            if row.get("close") is None:
                row = dict(row)
                row["close"] = rmp
                by_day[session_day] = row

    quote_path = yahoo_symbol.replace("^", "%5E")
    ordered_days = sorted(by_day)
    out: list[MarketObservation] = []
    for i, trade_day in enumerate(ordered_days):
        if trade_day < start or trade_day > end:
            continue
        row = by_day[trade_day]
        close = row.get("close")
        if close is None:
            continue  # fill-only: never persist inventable / empty closes
        pct = None
        if i > 0:
            prev = by_day[ordered_days[i - 1]].get("close")
            if prev:
                pct = round((close - prev) / prev * 100, 4)
        out.append(
            MarketObservation(
                symbol=display_symbol,
                display_name=display_name,
                market=market,
                trade_date=trade_day,
                timezone=timezone_name,
                open=row.get("open"),
                high=row.get("high"),
                low=row.get("low"),
                close=close,
                pct_change=pct,
                volume=row.get("volume"),
                currency=currency,
                unit=unit,
                provider="yahoo_chart",
                source_id=source_id,
                source_url=f"https://finance.yahoo.com/quote/{quote_path}",
                fetched_at=fetched,
                is_delayed=True,
                is_partial=row.get("open") is None and row.get("high") is None,
                is_mock=False,
            )
        )
    return out


def _num(val: Any) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return f
