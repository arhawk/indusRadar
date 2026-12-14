"""Optical quote collector — free press pages only; never invents ASP series."""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timezone

import httpx

from indusradar.collectors.base import Collector
from indusradar.collectors.documents import DOC_TYPE_NEWS, DocumentAdapter
from indusradar.collectors.health import SourceHealth
from indusradar.config_loader import WatchlistConfig
from indusradar.extract.body import extract_html_body
from indusradar.optical_metrics.config import load_optical_metrics_config
from indusradar.schemas import NewsDocument

UA = "indusRadar/0.1 (+local-research; optical-quote; contact: local)"

# Lightweight public listing pages (no paywall assumed). Soft-fail per URL.
_DEFAULT_PAGES = (
    ("trendforce_press", "https://www.trendforce.com/presscenter"),
)


class OpticalQuoteCollector(Collector[NewsDocument], DocumentAdapter):
    source_id = "optical_quote"
    document_type = DOC_TYPE_NEWS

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
        del start, end  # listing pages are point-in-time scrapes
        cfg = load_optical_metrics_config()
        fetched = datetime.now(timezone.utc)
        out: list[NewsDocument] = []
        health: list[SourceHealth] = []
        pages = list(_DEFAULT_PAGES)
        for src in cfg.quote.attempted_sources:
            if src.url and all(src.url != u for _, u in pages):
                pages.append((re.sub(r"\W+", "_", src.name.lower())[:40], src.url))

        headers = {"User-Agent": UA}
        with httpx.Client(timeout=40.0, follow_redirects=True, headers=headers) as client:
            for page_id, url in pages:
                try:
                    resp = client.get(url)
                    status = resp.status_code
                    resp.raise_for_status()
                    body = extract_html_body(resp.text) or resp.text
                    # Keep only pages that mention optical / 800G somewhere.
                    low = body.lower()
                    if not any(
                        k in low for k in ("800g", "optical", "光模块", "transceiver", "asp")
                    ):
                        health.append(
                            SourceHealth(
                                source_id=f"optical_quote:{page_id}",
                                ok=True,
                                item_count=0,
                                http_status=status,
                                checked_at=fetched,
                                error="page fetched; no optical/800G keywords",
                            )
                        )
                        continue
                    title = f"Optical quote scan: {page_id}"
                    digest = hashlib.sha256(f"{url}|{body[:2000]}".encode()).hexdigest()
                    out.append(
                        NewsDocument(
                            title=title,
                            summary=body[:1500],
                            content=body[:20000],
                            content_excerpt=body[:800],
                            url=url,
                            publisher=page_id,
                            published_at=fetched,
                            fetched_at=fetched,
                            language="en",
                            source_id=self.source_id,
                            source_name="optical_quote_public",
                            source_tier="C",
                            source_category="industry_price_press",
                            document_type=DOC_TYPE_NEWS,
                            content_hash=digest,
                            raw_metadata={"page_id": page_id},
                            is_mock=False,
                        )
                    )
                    health.append(
                        SourceHealth(
                            source_id=f"optical_quote:{page_id}",
                            ok=True,
                            item_count=1,
                            http_status=status,
                            checked_at=fetched,
                        )
                    )
                except Exception as exc:  # noqa: BLE001
                    health.append(
                        SourceHealth(
                            source_id=f"optical_quote:{page_id}",
                            ok=False,
                            error=str(exc)[:400],
                            checked_at=fetched,
                        )
                    )

        ok_any = any(h.ok for h in health) if health else False
        health.insert(
            0,
            SourceHealth(
                source_id=self.source_id,
                ok=ok_any,
                item_count=len(out),
                checked_at=fetched,
                error=None if ok_any else "all optical quote pages failed",
            ),
        )
        self.last_health = health
        return out, health
