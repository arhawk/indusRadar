"""China Government Procurement (CCGP) tender list adapter — soft-fail HTML parse.

List search stays captcha-free. Award notices optionally fetch detail HTML to
extract labeled 中标/成交金额 into raw_metadata (no invented numbers).
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin

import httpx

from indusradar.collectors.base import Collector
from indusradar.collectors.documents import DOC_TYPE_TENDER, DocumentAdapter
from indusradar.collectors.health import SourceHealth
from indusradar.config_loader import WatchlistConfig
from indusradar.industry_hard import (
    html_to_plain,
    is_award_notice_title,
    parse_cny_amount,
)
from indusradar.schemas import NewsDocument

SEARCH_URL = "https://search.ccgp.gov.cn/bxsearch"
SOURCE_HOME = "https://www.ccgp.gov.cn/"
UA = "indusRadar/0.1 (+local-research; contact: local)"

# Semiconductor / compute related search terms (public procurement cues).
DEFAULT_KEYWORDS = ("半导体", "光模块", "服务器", "GPU", "算力")
# Cap detail fetches per collect run (polite; soft-fail individually).
DEFAULT_DETAIL_LIMIT = 25


class TenderCcgpCollector(Collector[NewsDocument], DocumentAdapter):
    source_id = "ccgp_tenders"
    document_type = DOC_TYPE_TENDER

    def __init__(
        self,
        keywords: tuple[str, ...] | None = None,
        *,
        fetch_award_details: bool = True,
        detail_limit: int = DEFAULT_DETAIL_LIMIT,
    ) -> None:
        self.keywords = keywords or DEFAULT_KEYWORDS
        self.fetch_award_details = fetch_award_details
        self.detail_limit = detail_limit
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
            with httpx.Client(
                timeout=45.0, follow_redirects=True, headers={"User-Agent": UA}
            ) as client:
                for kw in self.keywords:
                    try:
                        docs, h = _search_keyword(client, kw, start, end, fetched)
                        out.extend(docs)
                        health.append(h)
                    except Exception as exc:  # noqa: BLE001 — soft-fail per keyword
                        health.append(
                            SourceHealth(
                                source_id=f"ccgp_tenders:{kw}",
                                ok=False,
                                error=str(exc)[:400],
                                checked_at=fetched,
                            )
                        )
                # Deduplicate URLs within this collector before detail fetch.
                seen: set[str] = set()
                uniq: list[NewsDocument] = []
                for d in out:
                    if d.url in seen:
                        continue
                    seen.add(d.url)
                    uniq.append(d)
                out = uniq
                if self.fetch_award_details:
                    enriched, detail_h = _enrich_award_amounts(
                        client, out, fetched, limit=self.detail_limit
                    )
                    out = enriched
                    health.append(detail_h)
            ok_any = any(h.ok for h in health)
            amount_n = sum(
                1 for d in out if (d.raw_metadata or {}).get("amount_cny") is not None
            )
            health.insert(
                0,
                SourceHealth(
                    source_id=self.source_id,
                    ok=ok_any,
                    item_count=len(out),
                    checked_at=fetched,
                    error=(
                        None
                        if ok_any
                        else "all CCGP keyword searches failed"
                    ),
                ),
            )
            health.append(
                SourceHealth(
                    source_id="ccgp_tenders:amounts",
                    ok=amount_n > 0 or not self.fetch_award_details,
                    item_count=amount_n,
                    checked_at=fetched,
                    error=None if amount_n > 0 else "no award amounts parsed from details",
                )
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


def _search_keyword(
    client: httpx.Client,
    keyword: str,
    start: date,
    end: date,
    fetched: datetime,
) -> tuple[list[NewsDocument], SourceHealth]:
    params = {
        "searchtype": "1",
        "page_index": "1",
        "bidSort": "0",
        "buyerName": "",
        "projectId": "",
        "pinMu": "0",
        "bidType": "0",
        "dbselect": "bidx",
        "kw": keyword,
        "start_time": start.strftime("%Y:%m:%d"),
        "end_time": end.strftime("%Y:%m:%d"),
        "timeType": "6",
        "displayZone": "",
        "zoneId": "",
        "pppStatus": "0",
        "agentName": "",
    }
    url = f"{SEARCH_URL}?{urlencode(params)}"
    resp = client.get(url)
    resp.raise_for_status()
    items = _parse_result_list(resp.text, base=SEARCH_URL)
    docs: list[NewsDocument] = []
    date_re = re.compile(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})")
    latest: datetime | None = None
    for title, href, date_hint in items:
        if not title or not href:
            continue
        pub: datetime | None = None
        if date_hint:
            m = date_re.search(date_hint)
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
                title=f"[政府采购] {title[:180]}",
                summary=f"keyword={keyword}",
                url=href,
                publisher="中国政府采购网",
                published_at=pub,
                fetched_at=fetched,
                language="zh",
                source_id="ccgp_tenders",
                source_name="中国政府采购网",
                source_tier="B",
                source_category="tender",
                document_type=DOC_TYPE_TENDER,
                content_hash=digest,
                raw_metadata={"keyword": keyword, "date_hint": date_hint},
                is_mock=False,
            )
        )
    return docs[:40], SourceHealth(
        source_id=f"ccgp_tenders:{keyword}",
        ok=True,
        item_count=len(docs[:40]),
        http_status=resp.status_code,
        latest_published_at=latest,
        checked_at=fetched,
    )


def _enrich_award_amounts(
    client: httpx.Client,
    docs: list[NewsDocument],
    fetched: datetime,
    *,
    limit: int,
) -> tuple[list[NewsDocument], SourceHealth]:
    """Fetch award-notice detail pages and attach parsed CNY amounts."""
    fetched_n = 0
    parsed_n = 0
    errors = 0
    for doc in docs:
        if fetched_n >= limit:
            break
        if not is_award_notice_title(doc.title):
            continue
        fetched_n += 1
        try:
            resp = client.get(doc.url)
            resp.raise_for_status()
            plain = html_to_plain(resp.text)
            parsed = parse_cny_amount(plain)
            doc.content = plain[:8000] if plain else doc.content
            meta = dict(doc.raw_metadata or {})
            meta["detail_fetched"] = True
            meta["detail_http_status"] = resp.status_code
            if parsed and parsed.get("amount_type") in {"award", "contract"}:
                meta.update(
                    {
                        "amount_cny": parsed["amount_cny"],
                        "amount_raw": parsed["amount_raw"],
                        "unit_raw": parsed["unit_raw"],
                        "label": parsed["label"],
                        "amount_type": parsed["amount_type"],
                    }
                )
                doc.summary = (
                    f"{doc.summary or ''}; {parsed['label']}="
                    f"{parsed['amount_raw']}{parsed['unit_raw']}"
                ).strip("; ")
                parsed_n += 1
            else:
                meta["amount_parse"] = "no_labeled_award_amount"
            doc.raw_metadata = meta
        except Exception as exc:  # noqa: BLE001 — soft-fail per notice
            errors += 1
            meta = dict(doc.raw_metadata or {})
            meta["detail_error"] = str(exc)[:200]
            doc.raw_metadata = meta
    return docs, SourceHealth(
        source_id="ccgp_tenders:detail",
        ok=parsed_n > 0 or fetched_n == 0,
        item_count=parsed_n,
        checked_at=fetched,
        error=(
            None
            if errors == 0
            else f"detail_fetch_errors={errors}; parsed={parsed_n}/{fetched_n}"
        ),
    )


class _ResultParser(HTMLParser):
    """Best-effort parse of CCGP search result anchors + nearby date text."""

    def __init__(self) -> None:
        super().__init__()
        self.items: list[tuple[str, str, str | None]] = []
        self._href: str | None = None
        self._parts: list[str] = []
        self._in_li = False
        self._li_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs_d = dict(attrs)
        if tag.lower() == "li":
            self._in_li = True
            self._li_text = []
        if tag.lower() == "a":
            href = attrs_d.get("href")
            self._href = href
            self._parts = []

    def handle_data(self, data):
        if self._href is not None:
            self._parts.append(data)
        if self._in_li:
            self._li_text.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._href is not None:
            title = "".join(self._parts).strip()
            href = self._href
            self._href = None
            self._parts = []
            if title and href and "ccgp.gov.cn" in href:
                date_hint = "".join(self._li_text).strip() if self._in_li else None
                self.items.append((title, href, date_hint))
        if tag.lower() == "li":
            self._in_li = False
            self._li_text = []


def _parse_result_list(html: str, *, base: str) -> list[tuple[str, str, str | None]]:
    parser = _ResultParser()
    try:
        parser.feed(html)
    except Exception:  # noqa: BLE001
        return []
    out: list[tuple[str, str, str | None]] = []
    seen: set[str] = set()
    for title, href, hint in parser.items:
        full = urljoin(base, href)
        if full in seen:
            continue
        if len(title) < 6:
            continue
        seen.add(full)
        out.append((title, full, hint))
    return out
