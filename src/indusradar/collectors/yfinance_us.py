"""US equity daily bars via yfinance (free prototype; not a commercial license guarantee)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from indusradar.collectors.base import Collector
from indusradar.config_loader import WatchlistConfig
from indusradar.schemas import MarketObservation


class YFinanceUSCollector(Collector[MarketObservation]):
    source_id = "yfinance_us_daily"

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[MarketObservation]:
        import yfinance as yf

        equities = [e for e in config.enabled_equities() if e.market == "US"]
        if not equities:
            return []

        fetched = datetime.now(timezone.utc)
        # yfinance end is exclusive
        end_excl = end + timedelta(days=1)
        out: list[MarketObservation] = []

        for eq in equities:
            hist = yf.Ticker(eq.symbol).history(
                start=start.isoformat(),
                end=end_excl.isoformat(),
                auto_adjust=False,
            )
            if hist is None or hist.empty:
                continue
            for idx, row in hist.iterrows():
                trade_day = idx.date() if hasattr(idx, "date") else date.fromisoformat(str(idx)[:10])
                if trade_day < start or trade_day > end:
                    continue
                close = float(row["Close"]) if row.get("Close") == row.get("Close") else None
                prev_close = None
                # pct from Adj Close change if present else Close
                pct = None
                if "Close" in hist.columns:
                    loc = hist.index.get_loc(idx)
                    if isinstance(loc, int) and loc > 0:
                        prev = float(hist.iloc[loc - 1]["Close"])
                        if prev:
                            pct = round((close - prev) / prev * 100, 4) if close is not None else None
                out.append(
                    MarketObservation(
                        symbol=eq.symbol,
                        display_name=eq.name,
                        market="US",
                        trade_date=trade_day,
                        timezone="America/New_York",
                        open=_f(row, "Open"),
                        high=_f(row, "High"),
                        low=_f(row, "Low"),
                        close=close,
                        pct_change=pct,
                        volume=_f(row, "Volume"),
                        currency="USD",
                        unit="share",
                        provider="yfinance",
                        source_id=self.source_id,
                        source_url=f"https://finance.yahoo.com/quote/{eq.symbol}",
                        fetched_at=fetched,
                        is_delayed=True,
                        is_partial=False,
                        is_mock=False,
                    )
                )
        return out


def _f(row, key: str) -> float | None:
    if key not in row:
        return None
    val = row[key]
    if val != val:  # NaN
        return None
    return float(val)
