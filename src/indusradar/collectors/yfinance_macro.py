"""Yahoo macro proxies when FRED CSV is unreachable — clearly labeled, not ICE/FRED official."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from indusradar.collectors.base import Collector
from indusradar.config_loader import WatchlistConfig
from indusradar.schemas import MacroObservation

# series_id kept FRED-like for report slot mapping; provider marks proxy.
PROXY_SERIES = (
    ("DGS2", "2YY=F", "US 2Y yield proxy (Yahoo 2YY=F)", "percent",
     "Yahoo 2-year yield futures last; not FRED DGS2"),
    ("DGS10", "^TNX", "US 10Y yield proxy (Yahoo ^TNX)", "percent",
     "Yahoo ^TNX; not FRED DGS10"),
    ("DTWEXBGS", "DX-Y.NYB", "USD index proxy (Yahoo DX-Y.NYB)", "index",
     "Yahoo DX-Y.NYB USD index proxy; not ICE DXY and not FRED DTWEXBGS"),
)


class YFinanceMacroCollector(Collector[MacroObservation]):
    source_id = "yfinance_macro_proxy"

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[MacroObservation]:
        del config
        import yfinance as yf

        fetched = datetime.now(timezone.utc)
        end_excl = end + timedelta(days=1)
        out: list[MacroObservation] = []
        for series_id, yahoo, name, unit, note in PROXY_SERIES:
            hist = yf.Ticker(yahoo).history(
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
                val = row.get("Close")
                if val != val:
                    continue
                out.append(
                    MacroObservation(
                        series_id=series_id,
                        name=name,
                        observation_date=trade_day,
                        value=float(val),
                        unit=unit,
                        frequency="daily",
                        provider="yfinance_proxy",
                        source_id=self.source_id,
                        source_url=f"https://finance.yahoo.com/quote/{yahoo.replace('^', '%5E')}",
                        fetched_at=fetched,
                        notes=note,
                    )
                )
        return out
