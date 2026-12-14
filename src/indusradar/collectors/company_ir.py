"""Company IR press/RSS collector — free public feeds for CapEx context."""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from time import mktime

import feedparser
import httpx

from indusradar.collectors.base import Collector
from indusradar.collectors.documents import DOC_TYPE_ANNOUNCEMENT, DocumentAdapter
from indusradar.collectors.health import SourceHealth
from indusradar.config_loader import WatchlistConfig
from indusradar.optical_metrics.config import load_optical_metrics_config
from indusradar.schemas import NewsDocument

UA = "indusRadar/0.1 (+local-research; company-ir; contact: local)"


class CompanyIrCollector(Collector[NewsDocument], DocumentAdapter):
    source_id = "company_ir"
    document_type = DOC_TYPE_ANNOUNCEMENT

    def __init__(self) -> None:
        self.last_health: list[SourceHealth] = []

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[NewsDocument]:
        docs, _ = self.collect_documents(start, end, config)
        return docs

    def collect_documents(
        self, start: date, end: date, config: WatchlistConfig
    ) -> tuple[list[NewsDocument], list[SourceHealth]]:
        del config
        return self.collect_with_health(start, end)

    def collect_with_health(
        self, start: date, end: date
    ) -> tuple[list[NewsDocument], list[SourceHealth]]:
        cfg = load_optical_metrics_config()
        fetched = datetime.now(timezone.utc)
        out: list[NewsDocument] = []
        health: list[SourceHealth] = []
        headers = {"User-Agent": UA}
        with httpx.Client(timeout=35.0, follow_redirects=True, headers=headers) as client:
            for feed in cfg.company_ir.feeds:
                try:
                    docs, h = _fetch_feed(client, feed.ticker, feed.name, feed.url, start, end, fetched)
                    out.extend(docs)
                    health.append(h)
                except Exception as exc:  # noqa: BLE001
                    health.append(
                        SourceHealth(
                            source_id=f"company_ir:{feed.ticker}",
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
                ok=ok_any,
                item_count=len(out),
                checked_at=fetched,
                error=None if ok_any else "all IR feeds failed",
            ),
        )
        self.last_health = health
        return out, health


def _fetch_feed(
    client: httpx.Client,
    ticker: str,
    name: str,
    url: str,
    start: date,
    end: date,
    fetched: datetime,
) -> tuple[list[NewsDocument], SourceHealth]:
    resp = client.get(url)
    status = resp.status_code
    resp.raise_for_status()
    parsed = feedparser.parse(resp.text)
    docs: list[NewsDocument] = []
    latest_pub: datetime | None = None
    for entry in parsed.entries:
        published = _entry_datetime(entry)
        if published is not None:
            d = published.date()
            if d < start or d > end:
                continue
            if latest_pub is None or published > latest_pub:
                latest_pub = published
        title = (getattr(entry, "title", None) or "").strip() or f"{ticker} IR item"
        link = (getattr(entry, "link", None) or url).strip()
        summary = (getattr(entry, "summary", None) or getattr(entry, "description", None) or "")[
            :4000
        ]
        body = f"{title}\n{summary}"
        digest = hashlib.sha256(f"{link}|{title}".encode()).hexdigest()
        docs.append(
            NewsDocument(
                title=f"[{ticker}] {title}"[:500],
                summary=summary[:2000] or None,
                content=body,
                content_excerpt=body[:800],
                url=link,
                publisher=name,
                published_at=published,
                fetched_at=fetched,
                language="en",
                source_id="company_ir",
                source_name=f"{name} IR",
                source_tier="A",
                source_category="company_ir",
                document_type=DOC_TYPE_ANNOUNCEMENT,
                content_hash=digest,
                raw_metadata={"ticker": ticker, "feed_url": url},
                is_mock=False,
            )
        )
    return docs, SourceHealth(
        source_id=f"company_ir:{ticker}",
        ok=True,
        item_count=len(docs),
        http_status=status,
        latest_published_at=latest_pub,
        checked_at=fetched,
    )


def _entry_datetime(entry: object) -> datetime | None:
    published = getattr(entry, "published_parsed", None)
    if published:
        try:
            return datetime.fromtimestamp(mktime(published), tz=timezone.utc)
        except (OverflowError, ValueError, TypeError):
            pass
    raw = getattr(entry, "published", None) or getattr(entry, "updated", None)
    if isinstance(raw, str) and raw.strip():
        try:
            dt = parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except (TypeError, ValueError, IndexError):
            return None
    return None
