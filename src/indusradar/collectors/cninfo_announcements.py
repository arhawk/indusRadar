"""巨潮资讯 A-share announcement adapter — soft-fail; no invented filings."""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timezone
from typing import Any

import httpx

from indusradar.collectors.base import Collector
from indusradar.collectors.documents import DOC_TYPE_ANNOUNCEMENT, DocumentAdapter
from indusradar.collectors.health import SourceHealth
from indusradar.config_loader import WatchlistConfig
from indusradar.schemas import NewsDocument

QUERY_URL = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
SOURCE_URL = "https://www.cninfo.com.cn/"
UA = {
    "User-Agent": "indusRadar/0.1 (+local-research; contact: local)",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": "https://www.cninfo.com.cn/new/commonUrl?url=disclosure/list/notice",
}

# Public semiconductor / optical related A-share codes (watchlist-aligned).
DEFAULT_CODES = ("300308", "300502", "002281", "002371", "688981")


class CninfoAnnouncementsCollector(Collector[NewsDocument], DocumentAdapter):
    source_id = "cninfo_filings"
    document_type = DOC_TYPE_ANNOUNCEMENT

    def __init__(self, stock_codes: tuple[str, ...] | None = None) -> None:
        self.stock_codes = stock_codes or DEFAULT_CODES
        self.last_health: list[SourceHealth] = []

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[NewsDocument]:
        docs, _ = self.collect_documents(start, end, config)
        return docs

    def collect_documents(
        self, start: date, end: date, config: WatchlistConfig
    ) -> tuple[list[NewsDocument], list[SourceHealth]]:
        del config
        fetched = datetime.now(timezone.utc)
        out: list[NewsDocument] = []
        health: list[SourceHealth] = []
        try:
            with httpx.Client(timeout=45.0, follow_redirects=True, headers=UA) as client:
                for code in self.stock_codes:
                    try:
                        docs, h = _query_code(client, code, start, end, fetched)
                        out.extend(docs)
                        health.append(h)
                    except Exception as exc:  # noqa: BLE001 — soft-fail per code
                        health.append(
                            SourceHealth(
                                source_id=f"cninfo_filings:{code}",
                                ok=False,
                                error=str(exc)[:400],
                                checked_at=fetched,
                            )
                        )
            ok_any = any(h.ok for h in health)
            health.insert(
                0,
                SourceHealth(
                    source_id=self.source_id,
                    ok=ok_any or not self.stock_codes,
                    item_count=len(out),
                    checked_at=fetched,
                    error=None if ok_any else "all cninfo code queries failed",
                ),
            )
        except Exception as exc:  # noqa: BLE001
            health = [
                SourceHealth(
                    source_id=self.source_id,
                    ok=False,
                    error=str(exc)[:400],
                    checked_at=fetched,
                )
            ]
        self.last_health = health
        return out, health


def _query_code(
    client: httpx.Client,
    code: str,
    start: date,
    end: date,
    fetched: datetime,
) -> tuple[list[NewsDocument], SourceHealth]:
    # Plate codes: sz/sh inferred from listing range (SSE 6xxxxx, SZSE otherwise).
    column = "sse" if code.startswith(("6", "9")) else "szse"
    form = {
        "pageNum": "1",
        "pageSize": "30",
        "column": column,
        "tabName": "fulltext",
        "plate": "",
        "stock": f"{code}",
        "searchkey": "",
        "secid": "",
        "category": "",
        "trade": "",
        "seDate": f"{start.isoformat()}~{end.isoformat()}",
        "sortName": "",
        "sortType": "",
        "isHLtitle": "true",
    }
    resp = client.post(QUERY_URL, data=form)
    resp.raise_for_status()
    payload: dict[str, Any] = resp.json()
    announcements = payload.get("announcements") or []
    docs: list[NewsDocument] = []
    latest: datetime | None = None
    for item in announcements:
        if not isinstance(item, dict):
            continue
        title = (item.get("announcementTitle") or "").strip()
        adj_url = (item.get("adjunctUrl") or "").strip()
        ann_id = str(item.get("announcementId") or "").strip()
        time_ms = item.get("announcementTime")
        if not title:
            continue
        pub: datetime | None = None
        if isinstance(time_ms, (int, float)):
            pub = datetime.fromtimestamp(float(time_ms) / 1000.0, tz=timezone.utc)
            if pub.date() < start or pub.date() > end:
                continue
            if latest is None or pub > latest:
                latest = pub
        if adj_url.startswith("http"):
            url = adj_url
        elif adj_url:
            url = f"http://static.cninfo.com.cn/{adj_url.lstrip('/')}"
        elif ann_id:
            url = f"https://www.cninfo.com.cn/new/disclosure/detail?stockCode={code}&announcementId={ann_id}"
        else:
            continue
        digest = hashlib.sha256(url.encode()).hexdigest()
        docs.append(
            NewsDocument(
                title=f"[巨潮] {code} {title[:180]}",
                summary=None,
                url=url,
                publisher="巨潮资讯",
                published_at=pub,
                fetched_at=fetched,
                language="zh",
                source_id="cninfo_filings",
                source_name="巨潮资讯",
                source_tier="A",
                source_category="company_filings",
                document_type=DOC_TYPE_ANNOUNCEMENT,
                content_hash=digest,
                raw_metadata={
                    "stock_code": code,
                    "announcement_id": ann_id or None,
                    "adjunct_type": item.get("adjunctType"),
                },
                is_mock=False,
            )
        )
    return docs, SourceHealth(
        source_id=f"cninfo_filings:{code}",
        ok=True,
        item_count=len(docs),
        http_status=resp.status_code,
        latest_published_at=latest,
        checked_at=fetched,
    )
