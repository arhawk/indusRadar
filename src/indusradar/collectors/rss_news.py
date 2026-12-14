"""RSS news collector — per-feed isolation; metadata/title/summary only."""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from time import mktime

import feedparser
import httpx

from indusradar.collectors.base import Collector
from indusradar.collectors.documents import DOC_TYPE_NEWS, DocumentAdapter
from indusradar.collectors.health import SourceHealth
from indusradar.config_loader import SourceConfig, SourcesFile, WatchlistConfig
from indusradar.extract.body import extract_html_body
from indusradar.schemas import NewsDocument


class RSSNewsCollector(Collector[NewsDocument], DocumentAdapter):
    source_id = "rss_news"
    document_type = DOC_TYPE_NEWS

    def __init__(self, sources_file: SourcesFile) -> None:
        self.sources_file = sources_file
        self.last_health: list[SourceHealth] = []

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[NewsDocument]:
        docs, _ = self.collect_with_health(start, end, config)
        return docs

    def collect_documents(
        self, start: date, end: date, config: WatchlistConfig
    ) -> tuple[list[NewsDocument], list[SourceHealth]]:
        return self.collect_with_health(start, end, config)

    def collect_with_health(
        self, start: date, end: date, config: WatchlistConfig
    ) -> tuple[list[NewsDocument], list[SourceHealth]]:
        del config
        feeds = [
            s
            for s in self.sources_file.sources
            if s.enabled
            and (s.source_type == "rss" or s.access_method == "rss")
            and s.base_url
            and s.source_id != "mock_news"
        ]
        fetched = datetime.now(timezone.utc)
        out: list[NewsDocument] = []
        health: list[SourceHealth] = []
        headers = {"User-Agent": "indusRadar/0.1 (+local-research; contact: local)"}
        with httpx.Client(timeout=30.0, follow_redirects=True, headers=headers) as client:
            for src in feeds:
                docs, h = self._fetch_one_safe(client, src, start, end, fetched)
                out.extend(docs)
                health.append(h)
        ok_any = any(h.ok for h in health) if health else False
        health.insert(
            0,
            SourceHealth(
                source_id=self.source_id,
                ok=ok_any,
                item_count=len(out),
                checked_at=fetched,
                error=None if ok_any else ("all RSS feeds failed" if health else "no RSS feeds configured"),
            ),
        )
        self.last_health = health
        return out, health

    def _fetch_one_safe(
        self,
        client: httpx.Client,
        src: SourceConfig,
        start: date,
        end: date,
        fetched: datetime,
    ) -> tuple[list[NewsDocument], SourceHealth]:
        try:
            resp = client.get(src.base_url)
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
                title = (entry.get("title") or "").strip()
                link = (entry.get("link") or "").strip()
                if not title or not link:
                    continue
                summary_html = (entry.get("summary") or entry.get("description") or "").strip()
                content_html = ""
                if entry.get("content"):
                    try:
                        content_html = (entry.content[0].get("value") or "").strip()
                    except (IndexError, AttributeError, TypeError, KeyError):
                        content_html = ""
                body = extract_html_body(content_html) or extract_html_body(summary_html)
                summary = (extract_html_body(summary_html) or summary_html)[:800] or None
                if summary and len(summary) >= 800:
                    summary = summary[:800] + "…"
                digest = hashlib.sha256(link.encode()).hexdigest()
                docs.append(
                    NewsDocument(
                        title=title,
                        summary=summary,
                        content_excerpt=(body[:800] if body else None),
                        content=body,
                        url=link,
                        publisher=src.publisher or src.name,
                        published_at=published,
                        fetched_at=fetched,
                        language=src.language,
                        source_id=src.source_id,
                        source_name=src.name,
                        source_tier=src.evidence_tier_default or src.trust_tier or "C",
                        source_category=src.source_category or "professional_media",
                        document_type=DOC_TYPE_NEWS,
                        content_hash=digest,
                        is_mock=False,
                    )
                )
            return docs, SourceHealth(
                source_id=f"rss_news:{src.source_id}",
                ok=True,
                item_count=len(docs),
                http_status=status,
                latest_published_at=latest_pub,
                checked_at=fetched,
            )
        except Exception as exc:  # noqa: BLE001 — isolate feed failures
            return [], SourceHealth(
                source_id=f"rss_news:{src.source_id}",
                ok=False,
                item_count=0,
                http_status=getattr(exc, "response", None).status_code
                if getattr(exc, "response", None) is not None
                else None,
                error=str(exc)[:400],
                checked_at=fetched,
            )


def _entry_datetime(entry) -> datetime | None:
    if getattr(entry, "published_parsed", None):
        return datetime.fromtimestamp(mktime(entry.published_parsed), tz=timezone.utc)
    if getattr(entry, "updated_parsed", None):
        return datetime.fromtimestamp(mktime(entry.updated_parsed), tz=timezone.utc)
    for key in ("published", "updated"):
        raw = entry.get(key)
        if not raw:
            continue
        try:
            dt = parsedate_to_datetime(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except (TypeError, ValueError, IndexError):
            continue
    return None
