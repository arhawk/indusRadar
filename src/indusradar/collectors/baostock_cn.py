"""A-share daily bars via BaoStock (free backup / MVP path when AKShare is limited)."""

from __future__ import annotations

from datetime import date, datetime, timezone

from indusradar.collectors.base import Collector
from indusradar.config_loader import WatchlistConfig
from indusradar.schemas import MarketObservation


def _to_bs_code(symbol: str) -> str:
    s = symbol.strip().upper()
    if s.startswith(("SH.", "SZ.", "BJ.")):
        return s.lower()
    if "." in s:
        code, mkt = s.split(".", 1)
        return f"{mkt.lower()}.{code}"
    # bare 6-digit: infer exchange
    if s.startswith(("5", "6", "9")):
        return f"sh.{s}"
    return f"sz.{s}"


class BaoStockCNCollector(Collector[MarketObservation]):
    source_id = "baostock_cn_daily"

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[MarketObservation]:
        import baostock as bs

        equities = [e for e in config.enabled_equities() if e.market == "CN"]
        if not equities:
            return []

        lg = bs.login()
        if lg.error_code != "0":
            raise RuntimeError(f"BaoStock login failed: {lg.error_msg}")

        fetched = datetime.now(timezone.utc)
        out: list[MarketObservation] = []
        try:
            for eq in equities:
                code = _to_bs_code(eq.symbol)
                rs = bs.query_history_k_data_plus(
                    code,
                    "date,code,open,high,low,close,volume,pctChg",
                    start_date=start.isoformat(),
                    end_date=end.isoformat(),
                    frequency="d",
                    adjustflag="3",  # unadjusted close for daily display
                )
                if rs.error_code != "0":
                    continue
                while rs.error_code == "0" and rs.next():
                    row = rs.get_row_data()
                    # date,code,open,high,low,close,volume,pctChg
                    if not row or not row[0]:
                        continue
                    trade_day = date.fromisoformat(row[0])
                    out.append(
                        MarketObservation(
                            symbol=eq.symbol,
                            display_name=eq.name,
                            market="CN",
                            trade_date=trade_day,
                            timezone="Asia/Shanghai",
                            open=_num(row[2]),
                            high=_num(row[3]),
                            low=_num(row[4]),
                            close=_num(row[5]),
                            pct_change=_num(row[7]),
                            volume=_num(row[6]),
                            currency="CNY",
                            unit="share_unadj",
                            provider="baostock",
                            source_id=self.source_id,
                            source_url="http://baostock.com/",
                            fetched_at=fetched,
                            is_delayed=False,
                            is_partial=False,
                            is_mock=False,
                        )
                    )
        finally:
            bs.logout()
        return out


def _num(v: str | None) -> float | None:
    if v is None or v == "" or v == "None":
        return None
    try:
        return float(v)
    except ValueError:
        return None
