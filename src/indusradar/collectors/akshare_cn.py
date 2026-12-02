"""A-share daily via AKShare (preferred when available; may rate-limit)."""

from __future__ import annotations

from datetime import date, datetime, timezone

from indusradar.collectors.base import Collector
from indusradar.config_loader import WatchlistConfig
from indusradar.schemas import MarketObservation


def _bare_code(symbol: str) -> str:
    s = symbol.strip()
    if "." in s:
        return s.split(".", 1)[0]
    return s


class AKShareCNCollector(Collector[MarketObservation]):
    source_id = "akshare_cn_daily"

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[MarketObservation]:
        import akshare as ak

        equities = [e for e in config.enabled_equities() if e.market == "CN"]
        if not equities:
            return []

        fetched = datetime.now(timezone.utc)
        out: list[MarketObservation] = []
        fn = getattr(ak, "stock_zh_a_hist_em", None) or getattr(ak, "stock_zh_a_hist", None)
        if fn is None:
            raise RuntimeError("AKShare daily hist API not found in installed version")

        for eq in equities:
            # Unadjusted close for daily display (spec: do not mix qfq with unadj).
            df = fn(
                symbol=_bare_code(eq.symbol),
                period="daily",
                start_date=start.strftime("%Y%m%d"),
                end_date=end.strftime("%Y%m%d"),
                adjust="",
            )
            if df is None or df.empty:
                continue
            # Column names vary; map loosely
            colmap = {str(c): c for c in df.columns}
            date_col = next((colmap[k] for k in colmap if "日期" in k or k.lower() == "date"), None)
            close_col = next((colmap[k] for k in colmap if "收盘" in k or k.lower() == "close"), None)
            if date_col is None or close_col is None:
                raise RuntimeError(f"AKShare unexpected columns: {list(df.columns)}")
            open_col = next((colmap[k] for k in colmap if "开盘" in k or k.lower() == "open"), None)
            high_col = next((colmap[k] for k in colmap if "最高" in k or k.lower() == "high"), None)
            low_col = next((colmap[k] for k in colmap if "最低" in k or k.lower() == "low"), None)
            vol_col = next((colmap[k] for k in colmap if "成交量" in k or k.lower() == "volume"), None)
            pct_col = next((colmap[k] for k in colmap if "涨跌幅" in k or "pct" in k.lower()), None)

            for _, row in df.iterrows():
                raw_d = row[date_col]
                trade_day = date.fromisoformat(str(raw_d)[:10])
                if trade_day < start or trade_day > end:
                    continue
                out.append(
                    MarketObservation(
                        symbol=eq.symbol,
                        display_name=eq.name,
                        market="CN",
                        trade_date=trade_day,
                        timezone="Asia/Shanghai",
                        open=_f(row, open_col),
                        high=_f(row, high_col),
                        low=_f(row, low_col),
                        close=_f(row, close_col),
                        pct_change=_f(row, pct_col),
                        volume=_f(row, vol_col),
                        currency="CNY",
                        unit="share_unadj",
                        provider="akshare",
                        source_id=self.source_id,
                        source_url="https://akshare.akfamily.xyz/",
                        fetched_at=fetched,
                        is_delayed=False,
                        is_partial=False,
                        is_mock=False,
                    )
                )
        return out


def _f(row, col) -> float | None:
    if col is None:
        return None
    val = row[col]
    try:
        if val != val:
            return None
        return float(val)
    except (TypeError, ValueError):
        return None
