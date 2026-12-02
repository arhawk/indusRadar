"""RSS news collector — metadata/title/summary only; no paywall bypass."""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from time import mktime

import feedparser
import httpx

from indusradar.collectors.base import Collector
from indusradar.config_loader import SourceConfig, SourcesFile, WatchlistConfig
from indusradar.schemas import NewsDocument


class RSSNewsCollector(Collector[NewsDocument]):
    source_id = "rss_news"

    def __init__(self, sources_file: SourcesFile) -> None:
        self.sources_file = sources_file

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[NewsDocument]:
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
        headers = {"User-Agent": "indusRadar/0.1 (+local-research)"}
        with httpx.Client(timeout=30.0, follow_redirects=True, headers=headers) as client:
            for src in feeds:
                out.extend(self._fetch_one(client, src, start, end, fetched))
        return out

    def _fetch_one(
        self,
        client: httpx.Client,
        src: SourceConfig,
        start: date,
        end: date,
        fetched: datetime,
    ) -> list[NewsDocument]:
        resp = client.get(src.base_url)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.text)
        docs: list[NewsDocument] = []
        for entry in parsed.entries:
            published = _entry_datetime(entry)
            if published is not None:
                d = published.date()
                if d < start or d > end:
                    continue
            title = (entry.get("title") or "").strip()
            link = (entry.get("link") or "").strip()
            if not title or not link:
                continue
            summary = (entry.get("summary") or entry.get("description") or "").strip()
            # Keep short excerpt only
            if len(summary) > 800:
                summary = summary[:800] + "…"
            digest = hashlib.sha256(link.encode()).hexdigest()
            docs.append(
                NewsDocument(
                    title=title,
                    summary=summary or None,
                    content_excerpt=None,
                    url=link,
                    publisher=src.publisher or src.name,
                    published_at=published,
                    fetched_at=fetched,
                    language=src.language,
                    source_id=src.source_id,
                    source_tier=src.evidence_tier_default or src.trust_tier or "C",
                    source_category=src.source_category or "professional_media",
                    content_hash=digest,
                    is_mock=False,
                )
            )
        return docs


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
