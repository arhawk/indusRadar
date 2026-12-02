"""FRED macro series via public CSV (no key required for graph CSV)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from io import StringIO

import httpx
import pandas as pd

from indusradar.collectors.base import Collector
from indusradar.config_loader import WatchlistConfig
from indusradar.schemas import MacroObservation

# Verified FRED series codes (not ICE DXY).
DEFAULT_SERIES = (
    ("DGS2", "US 2Y Treasury Yield", "percent"),
    ("DGS10", "US 10Y Treasury Yield", "percent"),
    ("DTWEXBGS", "Trade Weighted US Dollar Index: Broad, Goods", "index"),
)


class FredMacroCollector(Collector[MacroObservation]):
    source_id = "fred_macro"

    def __init__(self, series: tuple[tuple[str, str, str], ...] = DEFAULT_SERIES) -> None:
        self.series = series

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[MacroObservation]:
        del config  # series list is fixed for MVP
        fetched = datetime.now(timezone.utc)
        out: list[MacroObservation] = []
        headers = {"User-Agent": "indusRadar/0.1 (+local-research)"}
        errors: list[str] = []
        with httpx.Client(timeout=60.0, follow_redirects=True, headers=headers) as client:
            for series_id, name, unit in self.series:
                url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
                text = None
                for attempt in range(3):
                    try:
                        resp = client.get(url)
                        resp.raise_for_status()
                        text = resp.text
                        break
                    except Exception as exc:  # noqa: BLE001
                        if attempt == 2:
                            errors.append(f"{series_id}:{exc}")
                        else:
                            import time

                            time.sleep(1.5 * (attempt + 1))
                if text is None:
                    continue
                df = pd.read_csv(StringIO(text))
                if df.empty or len(df.columns) < 2:
                    continue
                date_col, val_col = df.columns[0], df.columns[1]
                for _, row in df.iterrows():
                    raw = str(row[date_col])[:10]
                    try:
                        obs_day = date.fromisoformat(raw)
                    except ValueError:
                        continue
                    if obs_day < start or obs_day > end:
                        continue
                    val = row[val_col]
                    if val == "." or val != val:
                        continue
                    out.append(
                        MacroObservation(
                            series_id=series_id,
                            name=name,
                            observation_date=obs_day,
                            value=float(val),
                            unit=unit,
                            frequency="daily",
                            provider="fred_csv",
                            source_id=self.source_id,
                            source_url=f"https://fred.stlouisfed.org/series/{series_id}",
                            fetched_at=fetched,
                            notes="DTWEXBGS is FRED broad dollar index, not ICE DXY"
                            if series_id == "DTWEXBGS"
                            else None,
                        )
                    )
        if not out and errors:
            raise RuntimeError("FRED fetch failed: " + "; ".join(errors)[:400])
        return out
