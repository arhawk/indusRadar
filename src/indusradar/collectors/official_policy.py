"""Official policy collectors: Federal Register (BIS), BIS news page, MIIT policy list."""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin

import httpx

from indusradar.collectors.base import Collector
from indusradar.collectors.documents import DOC_TYPE_POLICY, DocumentAdapter
from indusradar.collectors.health import SourceHealth
from indusradar.config_loader import WatchlistConfig
from indusradar.schemas import NewsDocument

UA = "indusRadar/0.1 (+local-research; contact: local)"


class OfficialPolicyCollector(Collector[NewsDocument], DocumentAdapter):
    """Aggregates FR/BIS/MIIT into NewsDocument rows with source_id per origin."""

    source_id = "official_policy"
    document_type = DOC_TYPE_POLICY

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
        fetched = datetime.now(timezone.utc)
        out: list[NewsDocument] = []
        health: list[SourceHealth] = []
        endpoints = (
            ("federal_register_bis", _federal_register_bis),
            ("bis_news_updates", _bis_news_updates),
            ("miit_electronics_policy", _miit_electronics_policy),
        )
        with httpx.Client(timeout=45.0, follow_redirects=True, headers={"User-Agent": UA}) as client:
            for child_id, fn in endpoints:
                prefixed = f"official_policy:{child_id}"
                try:
                    docs, h = fn(client, start, end, fetched)
                    out.extend(docs)
                    health.append(
                        SourceHealth(
                            source_id=prefixed,
                            ok=h.ok,
                            item_count=h.item_count,
                            http_status=h.http_status,
                            error=h.error,
                            latest_published_at=h.latest_published_at,
                            checked_at=h.checked_at or fetched,
                        )
                    )
                except Exception as exc:  # noqa: BLE001
                    health.append(
                        SourceHealth(
                            source_id=prefixed,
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
                error=None if ok_any else "all official policy endpoints failed",
            ),
        )
        self.last_health = health
        return out, health


def _federal_register_bis(
    client: httpx.Client, start: date, end: date, fetched: datetime
) -> tuple[list[NewsDocument], SourceHealth]:
    _federal_register_bis.source_id = "federal_register_bis"  # type: ignore[attr-defined]
    url = "https://www.federalregister.gov/api/v1/documents.json"
    # Agency slug "industry-and-security" is rejected by API; use term + Commerce filter.
    params = [
        ("per_page", "40"),
        ("order", "newest"),
        ("conditions[term]", "Bureau of Industry and Security"),
        ("conditions[agencies][]", "commerce-department"),
        ("conditions[publication_date][gte]", start.isoformat()),
        ("conditions[publication_date][lte]", end.isoformat()),
    ]
    resp = client.get(url, params=params)
    resp.raise_for_status()
    payload = resp.json()
    results = payload.get("results") or []
    docs: list[NewsDocument] = []
    latest: datetime | None = None
    for item in results:
        title = (item.get("title") or "").strip()
        html_url = (item.get("html_url") or item.get("pdf_url") or "").strip()
        pub = (item.get("publication_date") or "")[:10]
        if not title or not html_url or not pub:
            continue
        try:
            pday = date.fromisoformat(pub)
        except ValueError:
            continue
        if pday < start or pday > end:
            continue
        published = datetime(pday.year, pday.month, pday.day, tzinfo=timezone.utc)
        if latest is None or published > latest:
            latest = published
        abstract = (item.get("abstract") or "")[:800]
        digest = hashlib.sha256(html_url.encode()).hexdigest()
        docs.append(
            NewsDocument(
                title=f"[FR/BIS] {title}",
                summary=abstract or None,
                content=abstract or None,
                content_excerpt=(abstract[:800] if abstract else None),
                url=html_url,
                publisher="Federal Register / BIS",
                published_at=published,
                fetched_at=fetched,
                language="en",
                source_id="federal_register_bis",
                source_name="Federal Register",
                source_tier="A",
                source_category="official_policy",
                document_type=DOC_TYPE_POLICY,
                content_hash=digest,
                is_mock=False,
            )
        )
    return docs, SourceHealth(
        source_id="federal_register_bis",
        ok=True,
        item_count=len(docs),
        http_status=resp.status_code,
        latest_published_at=latest,
        checked_at=fetched,
    )


def _bis_news_updates(
    client: httpx.Client, start: date, end: date, fetched: datetime
) -> tuple[list[NewsDocument], SourceHealth]:
    _bis_news_updates.source_id = "bis_news_updates"  # type: ignore[attr-defined]
    url = "https://www.bis.gov/news-updates"
    resp = client.get(url)
    resp.raise_for_status()
    links = _extract_links(resp.text, base=url)
    skip = ("skip to", "homepage", "email notification", "regulations", "search", "menu")
    docs: list[NewsDocument] = []
    for title, href in links:
        if not title or not href or "bis.gov" not in href:
            continue
        low = title.lower()
        if any(s in low for s in skip):
            continue
        if len(title) < 24:
            continue
        if not any(k in href for k in ("/news-updates/", "/press-release", "/federal-register")):
            continue
        digest = hashlib.sha256(href.encode()).hexdigest()
        # List HTML often lacks per-item dates — store without inventing published_at.
        docs.append(
            NewsDocument(
                title=f"[BIS] {title[:200]}",
                summary=None,
                url=href,
                publisher="U.S. Bureau of Industry and Security",
                published_at=None,
                fetched_at=fetched,
                language="en",
                source_id="bis_news_updates",
                source_name="BIS News & Updates",
                source_tier="A",
                source_category="official_policy",
                document_type=DOC_TYPE_POLICY,
                content_hash=digest,
                is_mock=False,
            )
        )
    docs = docs[:30]
    return docs, SourceHealth(
        source_id="bis_news_updates",
        ok=True,
        item_count=len(docs),
        http_status=resp.status_code,
        checked_at=fetched,
        error="list page lacks reliable per-item dates; stored without published_at"
        if docs
        else None,
    )


def _miit_electronics_policy(
    client: httpx.Client, start: date, end: date, fetched: datetime
) -> tuple[list[NewsDocument], SourceHealth]:
    _miit_electronics_policy.source_id = "miit_electronics_policy"  # type: ignore[attr-defined]
    url = "https://www.miit.gov.cn/gyhxxhb/jgsj/dzxxsnew/zcwj/"
    resp = client.get(url)
    resp.raise_for_status()
    links = _extract_links(resp.text, base=url)
    docs: list[NewsDocument] = []
    date_re = re.compile(r"(20\d{2})[-年/.](\d{1,2})[-月/.](\d{1,2})")
    latest: datetime | None = None
    for title, href in links:
        if not title or len(title) < 4:
            continue
        if "miit.gov.cn" not in href:
            continue
        # Prefer policy-like paths
        if not any(k in href for k in ("/zcwj/", "/nart/", "/content/", "/art/")):
            continue
        pub: datetime | None = None
        m = date_re.search(title) or date_re.search(href)
        if m:
            try:
                pday = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                if pday < start or pday > end:
                    continue
                pub = datetime(pday.year, pday.month, pday.day, tzinfo=timezone.utc)
                if latest is None or pub > latest:
                    latest = pub
            except ValueError:
                pub = None
        digest = hashlib.sha256(href.encode()).hexdigest()
        docs.append(
            NewsDocument(
                title=f"[MIIT] {title[:200]}",
                summary=None,
                url=href,
                publisher="工业和信息化部",
                published_at=pub,
                fetched_at=fetched,
                language="zh",
                source_id="miit_electronics_policy",
                source_name="工业和信息化部",
                source_tier="A",
                source_category="official_policy",
                document_type=DOC_TYPE_POLICY,
                content_hash=digest,
                is_mock=False,
            )
        )
    docs = docs[:40]
    return docs, SourceHealth(
        source_id="miit_electronics_policy",
        ok=True,
        item_count=len(docs),
        http_status=resp.status_code,
        latest_published_at=latest,
        checked_at=fetched,
    )


class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "a":
            return
        href = dict(attrs).get("href")
        self._href = href
        self._parts = []

    def handle_data(self, data):
        if self._href is not None:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._href is not None:
            title = "".join(self._parts).strip()
            if title:
                self.links.append((title, self._href))
            self._href = None
            self._parts = []


def _extract_links(html: str, *, base: str) -> list[tuple[str, str]]:
    parser = _LinkParser()
    try:
        parser.feed(html)
    except Exception:  # noqa: BLE001
        return []
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for title, href in parser.links:
        full = urljoin(base, href)
        if full in seen:
            continue
        seen.add(full)
        out.append((title, full))
    return out
