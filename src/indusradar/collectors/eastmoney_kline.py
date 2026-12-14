"""East Money push2his kline fallback — free OHLCV for US names and CN ETF proxies.

Complements yfinance when daily closes are null. Uses public kline endpoints with
no API key. Only emits bars that include a real close (never invents).

Soft-fail design: transport/disconnect errors trip a circuit breaker so one dead
East Money endpoint cannot stall the whole collect pipeline.
"""

from __future__ import annotations

import time
from datetime import date, datetime, timezone
from typing import Any

import httpx

from indusradar.collectors.base import Collector
from indusradar.config_loader import WatchlistConfig
from indusradar.schemas import MarketObservation

KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
SOURCE_URL = "https://quote.eastmoney.com/"
UA = {
    "User-Agent": "Mozilla/5.0 (compatible; indusRadar/0.1; +local-research)",
    "Referer": "https://quote.eastmoney.com/",
}

# Fail fast — East Money is a fallback, not a critical path.
_TIMEOUT = httpx.Timeout(connect=5.0, read=8.0, write=5.0, pool=5.0)
_MAX_TRANSPORT_FAILURES = 2  # consecutive hard failures → skip rest of run
_RETRY_SLEEP_S = 0.4

# Hard-mapped index/ETF proxies (EM search is ambiguous for some US names).
# 100.NDX levels match Yahoo ^IXIC composite (EM labels it 纳斯达克).
INDEX_SECIDS: dict[str, str] = {
    "nasdaq_composite": "100.NDX",
    "sox": "251.SOX",
    "us_semi_etf_smh": "105.SMH",
    "cn_semiconductor": "1.512480",
    "cn_chip_etf": "0.159995",
}

_TRANSPORT_ERRORS = (
    httpx.TransportError,
    httpx.TimeoutException,
    httpx.RemoteProtocolError,
    httpx.ConnectError,
    httpx.ReadError,
    httpx.WriteError,
    httpx.PoolTimeout,
)


class EastMoneyKlineCollector(Collector[MarketObservation]):
    source_id = "eastmoney_kline_daily"

    def __init__(self) -> None:
        self.last_skip_reason: str | None = None
        self.last_attempted: int = 0
        self.last_ok_symbols: int = 0

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[MarketObservation]:
        fetched = datetime.now(timezone.utc)
        out: list[MarketObservation] = []
        self.last_skip_reason = None
        self.last_attempted = 0
        self.last_ok_symbols = 0
        # Request a few extra bars so pct_change can use prior close.
        lookback_bars = max(15, (end - start).days + 10)
        transport_failures = 0

        with httpx.Client(timeout=_TIMEOUT, follow_redirects=True, headers=UA) as client:
            first = True
            targets: list[dict[str, Any]] = []
            for eq in config.enabled_equities():
                if eq.market != "US":
                    continue
                targets.append(
                    {
                        "secid": f"105.{eq.symbol.upper()}",
                        "display_symbol": eq.symbol,
                        "display_name": eq.name,
                        "market": "US",
                        "timezone_name": "America/New_York",
                        "currency": "USD",
                        "unit": "share",
                    }
                )
            for idx in config.enabled_indices():
                secid = INDEX_SECIDS.get(idx.id)
                if not secid:
                    continue
                tz = "America/New_York" if idx.market == "US" else "Asia/Shanghai"
                currency = "USD" if idx.market == "US" else "CNY"
                unit = "index" if secid.startswith(("100.", "251.")) else "etf_share"
                targets.append(
                    {
                        "secid": secid,
                        "display_symbol": idx.id,
                        "display_name": idx.name,
                        "market": idx.market,
                        "timezone_name": tz,
                        "currency": currency,
                        "unit": unit,
                    }
                )

            for target in targets:
                if transport_failures >= _MAX_TRANSPORT_FAILURES:
                    self.last_skip_reason = (
                        f"circuit_open_after_{transport_failures}_transport_failures"
                    )
                    break
                if not first:
                    time.sleep(0.2)
                first = False
                self.last_attempted += 1
                bars, err = _kline_to_obs(
                    client,
                    secid=target["secid"],
                    display_symbol=target["display_symbol"],
                    display_name=target["display_name"],
                    market=target["market"],
                    timezone_name=target["timezone_name"],
                    currency=target["currency"],
                    unit=target["unit"],
                    start=start,
                    end=end,
                    lookback_bars=lookback_bars,
                    fetched=fetched,
                    source_id=self.source_id,
                )
                if err == "transport":
                    transport_failures += 1
                    continue
                if err:
                    # Soft empty / HTTP parse miss — do not trip breaker.
                    continue
                transport_failures = 0
                if bars:
                    self.last_ok_symbols += 1
                    out.extend(bars)

        if transport_failures >= _MAX_TRANSPORT_FAILURES and not self.last_skip_reason:
            self.last_skip_reason = (
                f"circuit_open_after_{transport_failures}_transport_failures"
            )
        return out


def _kline_to_obs(
    client: httpx.Client,
    *,
    secid: str,
    display_symbol: str,
    display_name: str | None,
    market: str,
    timezone_name: str,
    currency: str,
    unit: str,
    start: date,
    end: date,
    lookback_bars: int,
    fetched: datetime,
    source_id: str,
) -> tuple[list[MarketObservation], str | None]:
    raw, err = _fetch_klines(client, secid=secid, limit=lookback_bars)
    if err:
        return [], err
    if not raw:
        return [], "empty"

    parsed: list[tuple[date, dict[str, float | None]]] = []
    for line in raw:
        row = _parse_kline(line)
        if not row:
            continue
        trade_day, fields = row
        parsed.append((trade_day, fields))

    out: list[MarketObservation] = []
    for i, (trade_day, fields) in enumerate(parsed):
        if trade_day < start or trade_day > end:
            continue
        close = fields.get("close")
        if close is None:
            continue
        pct = None
        if i > 0:
            prev = parsed[i - 1][1].get("close")
            if prev:
                pct = round((close - prev) / prev * 100, 4)
        # Prefer EM-provided pct when prior bar missing from window edge.
        if pct is None and fields.get("pct_change") is not None:
            pct = fields["pct_change"]
        out.append(
            MarketObservation(
                symbol=display_symbol,
                display_name=display_name,
                market=market,
                trade_date=trade_day,
                timezone=timezone_name,
                open=fields.get("open"),
                high=fields.get("high"),
                low=fields.get("low"),
                close=close,
                pct_change=pct,
                volume=fields.get("volume"),
                currency=currency,
                unit=unit,
                provider="eastmoney_kline",
                source_id=source_id,
                source_url=SOURCE_URL,
                fetched_at=fetched,
                is_delayed=True,
                is_partial=False,
                is_mock=False,
            )
        )
    return out, None


def _fetch_klines(
    client: httpx.Client, *, secid: str, limit: int
) -> tuple[list[str], str | None]:
    params = {
        "secid": secid,
        "ut": "fa5fd1943c7b386f172d6893dbfba10b",
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
        "klt": 101,  # daily
        "fqt": 0,  # unadjusted
        "end": "20500101",
        "lmt": limit,
    }
    # One quick retry only for transport; then give up (caller may open circuit).
    last_err: str | None = None
    for attempt in range(2):
        try:
            resp = client.get(KLINE_URL, params=params)
            resp.raise_for_status()
            data = (resp.json() or {}).get("data") or {}
            return list(data.get("klines") or []), None
        except _TRANSPORT_ERRORS:
            last_err = "transport"
            if attempt == 0:
                time.sleep(_RETRY_SLEEP_S)
            continue
        except Exception:  # noqa: BLE001 — treat other failures as soft skip
            return [], "http"
    return [], last_err or "transport"


def _parse_kline(line: str) -> tuple[date, dict[str, float | None]] | None:
    # date,open,close,high,low,volume,amount,amplitude,pct,change,turnover
    parts = (line or "").split(",")
    if len(parts) < 6:
        return None
    try:
        trade_day = date.fromisoformat(parts[0][:10])
    except ValueError:
        return None
    close = _num(parts[2])
    if close is None:
        return None
    fields: dict[str, float | None] = {
        "open": _num(parts[1]),
        "close": close,
        "high": _num(parts[3]),
        "low": _num(parts[4]),
        "volume": _num(parts[5]),
        "pct_change": _num(parts[8]) if len(parts) > 8 else None,
    }
    return trade_day, fields


def _num(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    if f != f:
        return None
    return f
