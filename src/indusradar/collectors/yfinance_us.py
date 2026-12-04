"""Market bars via yfinance — US equities, verified indices, and Yahoo-listed CN ETFs.

Primary Yahoo-family collector. Null/stub closes may be filled by yahoo_chart_daily
(Yahoo 体系备用 — same family redundancy, not independent cross-validation) or by
eastmoney_kline_daily (separate vendor).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from indusradar.collectors.base import Collector
from indusradar.config_loader import WatchlistConfig
from indusradar.schemas import MarketObservation


class YFinanceUSCollector(Collector[MarketObservation]):
    """Historically named US collector; also pulls enabled Yahoo tickers for indices/ETFs."""

    source_id = "yfinance_us_daily"

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[MarketObservation]:
        import yfinance as yf

        fetched = datetime.now(timezone.utc)
        end_excl = end + timedelta(days=1)
        out: list[MarketObservation] = []

        for eq in config.enabled_equities():
            if eq.market != "US":
                continue
            out.extend(
                _history_to_obs(
                    yf,
                    yahoo_symbol=eq.symbol,
                    display_symbol=eq.symbol,
                    display_name=eq.name,
                    market="US",
                    timezone_name="America/New_York",
                    currency="USD",
                    unit="share",
                    start=start,
                    end=end,
                    end_excl=end_excl,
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
            unit = "index" if yahoo.startswith("^") else "etf_share"
            out.extend(
                _history_to_obs(
                    yf,
                    yahoo_symbol=yahoo,
                    display_symbol=idx.id,
                    display_name=idx.name,
                    market=idx.market,
                    timezone_name=tz,
                    currency=currency,
                    unit=unit,
                    start=start,
                    end=end,
                    end_excl=end_excl,
                    fetched=fetched,
                    source_id=self.source_id,
                    instrument_note=idx.note,
                )
            )
        return out


def _history_to_obs(
    yf,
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
    end_excl: date,
    fetched: datetime,
    source_id: str,
    instrument_note: str | None = None,
) -> list[MarketObservation]:
    del instrument_note  # retained in config/notes; not a price field
    hist = yf.Ticker(yahoo_symbol).history(
        start=start.isoformat(),
        end=end_excl.isoformat(),
        auto_adjust=False,
    )
    if hist is None or hist.empty:
        return []
    out: list[MarketObservation] = []
    for idx, row in hist.iterrows():
        trade_day = idx.date() if hasattr(idx, "date") else date.fromisoformat(str(idx)[:10])
        if trade_day < start or trade_day > end:
            continue
        close = _f(row, "Close")
        open_ = _f(row, "Open")
        high = _f(row, "High")
        low = _f(row, "Low")
        pct = None
        loc = hist.index.get_loc(idx)
        if isinstance(loc, int) and loc > 0 and close is not None:
            prev = _f(hist.iloc[loc - 1], "Close")
            if prev:
                pct = round((close - prev) / prev * 100, 4)
        quote_path = yahoo_symbol.replace("^", "%5E")
        out.append(
            MarketObservation(
                symbol=display_symbol,
                display_name=display_name,
                market=market,
                trade_date=trade_day,
                timezone=timezone_name,
                open=open_,
                high=high,
                low=low,
                close=close,
                pct_change=pct,
                volume=_f(row, "Volume"),
                currency=currency,
                unit=unit,
                provider="yfinance",
                source_id=source_id,
                source_url=f"https://finance.yahoo.com/quote/{quote_path}",
                fetched_at=fetched,
                is_delayed=True,
                # Yahoo sometimes returns OHLV with null close (open-only stub).
                is_partial=close is None,
                is_mock=False,
            )
        )
    return out


def _f(row, key: str) -> float | None:
    try:
        val = row[key]
    except Exception:
        return None
    if val != val:  # NaN
        return None
    return float(val)
