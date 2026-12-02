"""Northbound (沪深股通) post-close summary via East Money datacenter + kamt close.

MUTUAL_TYPE on RPT_MUTUAL_DEAL_HISTORY:
  001 沪股通, 003 深股通, 005 北向合计
  002/004/006 南向 (stored only for optional cross-check; report slot is 北向)

Amounts are 万元 as published. Northbound NET_DEAL_AMT stopped after ~2024-08-16;
we persist DEAL_AMT always and NET only when the API returns a non-null value
(never invent / never infer from southbound).
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

import httpx

from indusradar.collectors.base import Collector
from indusradar.config_loader import WatchlistConfig
from indusradar.schemas import MacroObservation

HISTORY_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
KAMT_URL = "https://push2.eastmoney.com/api/qt/kamt/get"
SOURCE_URL = "https://data.eastmoney.com/hsgt/index.html"

# Northbound boards we always persist.
NORTH_TYPES: dict[str, tuple[str, str]] = {
    "001": ("HSGT_SH_DEAL_AMT", "沪股通成交额"),
    "003": ("HSGT_SZ_DEAL_AMT", "深股通成交额"),
    "005": ("HSGT_NORTH_DEAL_AMT", "北向成交额"),
}
NORTH_NET_SERIES = ("HSGT_NORTH_NET", "北向净买入额")
SH_NET_SERIES = ("HSGT_SH_NET", "沪股通净买入额")
SZ_NET_SERIES = ("HSGT_SZ_NET", "深股通净买入额")
NET_BY_TYPE = {
    "001": SH_NET_SERIES,
    "003": SZ_NET_SERIES,
    "005": NORTH_NET_SERIES,
}

UA = {
    "User-Agent": "indusRadar/0.1 (+local-research)",
    "Referer": "https://data.eastmoney.com/",
}


class EastMoneyHSGTCollector(Collector[MacroObservation]):
    source_id = "eastmoney_hsgt"

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[MacroObservation]:
        del config
        fetched = datetime.now(timezone.utc)
        out: list[MacroObservation] = []
        errors: list[str] = []

        with httpx.Client(timeout=45.0, follow_redirects=True, headers=UA) as client:
            by_day = _fetch_history(client, start, end, errors)
            kamt = _fetch_kamt(client, errors)

        for day, boards in sorted(by_day.items()):
            for mt, series_id, name in (
                ("001", *NORTH_TYPES["001"]),
                ("003", *NORTH_TYPES["003"]),
                ("005", *NORTH_TYPES["005"]),
            ):
                row = boards.get(mt)
                if not row:
                    continue
                deal = row.get("DEAL_AMT")
                if deal is None:
                    continue
                notes = f"MUTUAL_TYPE={mt}; unit=万元"
                lead = row.get("LEAD_STOCKS_NAME")
                if lead:
                    notes += f"; lead={lead}"
                out.append(
                    MacroObservation(
                        series_id=series_id,
                        name=name,
                        observation_date=day,
                        value=float(deal),
                        unit="万元",
                        frequency="daily",
                        provider="eastmoney_hsgt",
                        source_id=self.source_id,
                        source_url=SOURCE_URL,
                        fetched_at=fetched,
                        notes=notes,
                    )
                )
                net = row.get("NET_DEAL_AMT")
                if net is None:
                    continue
                net_id, net_name = NET_BY_TYPE[mt]
                out.append(
                    MacroObservation(
                        series_id=net_id,
                        name=net_name,
                        observation_date=day,
                        value=float(net),
                        unit="万元",
                        frequency="daily",
                        provider="eastmoney_hsgt",
                        source_id=self.source_id,
                        source_url=SOURCE_URL,
                        fetched_at=fetched,
                        notes=f"MUTUAL_TYPE={mt}; NET_DEAL_AMT; unit=万元",
                    )
                )

        # Same-day kamt close: turnover cross-check + official dayNetAmtIn (often 0
        # after northbound net disclosure stopped). Never fabricate net from this.
        if kamt:
            kamt_day = _parse_kamt_day(kamt)
            if kamt_day is not None and start <= kamt_day <= end:
                hk2sh = kamt.get("hk2sh") or {}
                hk2sz = kamt.get("hk2sz") or {}
                for board, blob, series_id, name in (
                    ("hk2sh", hk2sh, "HSGT_SH_KAMT_TURNOVER", "沪股通当日成交额(kamt)"),
                    ("hk2sz", hk2sz, "HSGT_SZ_KAMT_TURNOVER", "深股通当日成交额(kamt)"),
                ):
                    raw = blob.get("buySellAmt")
                    if raw is None:
                        continue
                    # kamt buySellAmt is 100× history DEAL_AMT (万元).
                    wan = round(float(raw) / 100.0, 4)
                    out.append(
                        MacroObservation(
                            series_id=series_id,
                            name=name,
                            observation_date=kamt_day,
                            value=wan,
                            unit="万元",
                            frequency="daily",
                            provider="eastmoney_kamt",
                            source_id=self.source_id,
                            source_url=SOURCE_URL,
                            fetched_at=fetched,
                            notes=(
                                f"kamt.{board}.buySellAmt/100; "
                                f"dayNetAmtIn={blob.get('dayNetAmtIn')}; "
                                f"status={blob.get('status')}; "
                                "北向净买入官方实时/日频披露已停(约2024-08起)"
                            ),
                        )
                    )
                north_turn = 0.0
                have = 0
                for blob in (hk2sh, hk2sz):
                    raw = blob.get("buySellAmt")
                    if raw is None:
                        continue
                    north_turn += float(raw) / 100.0
                    have += 1
                if have == 2:
                    out.append(
                        MacroObservation(
                            series_id="HSGT_NORTH_KAMT_TURNOVER",
                            name="北向当日成交额(kamt合计)",
                            observation_date=kamt_day,
                            value=round(north_turn, 4),
                            unit="万元",
                            frequency="daily",
                            provider="eastmoney_kamt",
                            source_id=self.source_id,
                            source_url=SOURCE_URL,
                            fetched_at=fetched,
                            notes=(
                                "hk2sh+hk2sz buySellAmt/100; "
                                "净流入字段停披后仅存成交额"
                            ),
                        )
                    )

        if not out and errors:
            raise RuntimeError("East Money HSGT fetch failed: " + "; ".join(errors)[:400])
        return out


def _fetch_history(
    client: httpx.Client,
    start: date,
    end: date,
    errors: list[str],
) -> dict[date, dict[str, dict[str, Any]]]:
    """Return {trade_date: {MUTUAL_TYPE: row}} for northbound types in range."""
    by_day: dict[date, dict[str, dict[str, Any]]] = {}
    for mt in ("001", "003", "005"):
        page = 1
        while page <= 40:
            params = {
                "reportName": "RPT_MUTUAL_DEAL_HISTORY",
                "columns": "ALL",
                "filter": f'(MUTUAL_TYPE="{mt}")',
                "pageNumber": page,
                "pageSize": 50,
                "sortColumns": "TRADE_DATE",
                "sortTypes": -1,
                "source": "WEB",
                "client": "WEB",
            }
            try:
                resp = client.get(HISTORY_URL, params=params)
                resp.raise_for_status()
                payload = resp.json()
            except Exception as exc:  # noqa: BLE001
                errors.append(f"history:{mt}:p{page}:{exc}")
                break
            result = payload.get("result") or {}
            rows = result.get("data") or []
            if not rows:
                break
            stop = False
            for row in rows:
                day = _parse_trade_date(row.get("TRADE_DATE"))
                if day is None:
                    continue
                if day > end:
                    continue
                if day < start:
                    stop = True
                    break
                by_day.setdefault(day, {})[mt] = row
            if stop:
                break
            pages = int(result.get("pages") or 1)
            if page >= pages:
                break
            page += 1
    return by_day


def _fetch_kamt(client: httpx.Client, errors: list[str]) -> dict[str, Any] | None:
    try:
        resp = client.get(
            KAMT_URL,
            params={
                "fields1": "f1,f2,f3,f4",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62",
                "ut": "b2884a393a59ad64002292a3e90d46a5",
            },
        )
        resp.raise_for_status()
        data = (resp.json() or {}).get("data")
        return data if isinstance(data, dict) else None
    except Exception as exc:  # noqa: BLE001
        errors.append(f"kamt:{exc}")
        return None


def _parse_trade_date(raw: Any) -> date | None:
    if raw is None:
        return None
    text = str(raw).strip()[:10]
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _parse_kamt_day(kamt: dict[str, Any]) -> date | None:
    for key in ("hk2sh", "hk2sz", "sh2hk", "sz2hk"):
        blob = kamt.get(key) or {}
        raw = blob.get("date2") or blob.get("date")
        if not raw:
            continue
        text = str(raw).strip()
        if len(text) == 10 and text[4] == "-":
            return _parse_trade_date(text)
        # "12-02" without year — assume current UTC year; caller window filters.
        if len(text) == 5 and text[2] == "-":
            today = datetime.now(timezone.utc).date()
            try:
                month, day = int(text[:2]), int(text[3:])
                return date(today.year, month, day)
            except ValueError:
                continue
    return None
