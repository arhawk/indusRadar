"""SEC EDGAR submissions metadata + primary-document text excerpts.

Free API; requires identifiable User-Agent (SEC Fair Access).
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone

import httpx

from indusradar.collectors.base import Collector
from indusradar.collectors.documents import DOC_TYPE_ANNOUNCEMENT, DocumentAdapter
from indusradar.collectors.health import SourceHealth
from indusradar.config_loader import WatchlistConfig
from indusradar.optical_metrics.config import load_optical_metrics_config
from indusradar.schemas import NewsDocument

# Watchlist tickers we care about for CapEx / filings context.
DEFAULT_TICKERS = ("NVDA", "MSFT", "AMZN", "GOOGL", "META", "AMD", "AVGO")

# SEC Fair Access: identifiable product + contact email required.
SEC_UA = "indusRadar research bot contact@example.com"

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


class SecFilingsCollector(Collector[NewsDocument], DocumentAdapter):
    source_id = "sec_edgar"
    document_type = DOC_TYPE_ANNOUNCEMENT

    def __init__(self, tickers: tuple[str, ...] = DEFAULT_TICKERS) -> None:
        self.tickers = tickers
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
        headers = {"User-Agent": SEC_UA, "Accept-Encoding": "gzip, deflate"}
        out: list[NewsDocument] = []
        health: list[SourceHealth] = []
        try:
            with httpx.Client(timeout=45.0, follow_redirects=True, headers=headers) as client:
                tickers_map = _load_ticker_ciks(client)
                for ticker in self.tickers:
                    cik = tickers_map.get(ticker.upper())
                    if not cik:
                        health.append(
                            SourceHealth(
                                source_id=f"sec_edgar:{ticker}",
                                ok=False,
                                error=f"CIK not found for {ticker}",
                                checked_at=fetched,
                            )
                        )
                        continue
                    try:
                        docs, h = _filings_for_cik(client, ticker, cik, start, end, fetched)
                        out.extend(docs)
                        health.append(h)
                    except Exception as exc:  # noqa: BLE001
                        health.append(
                            SourceHealth(
                                source_id=f"sec_edgar:{ticker}",
                                ok=False,
                                error=str(exc)[:400],
                                checked_at=fetched,
                            )
                        )
            # Aggregate health for parent source_id
            ok_any = any(h.ok for h in health)
            health.insert(
                0,
                SourceHealth(
                    source_id=self.source_id,
                    ok=ok_any,
                    item_count=len(out),
                    checked_at=fetched,
                    error=None if ok_any else "all ticker fetches failed",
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


def _load_ticker_ciks(client: httpx.Client) -> dict[str, str]:
    url = "https://www.sec.gov/files/company_tickers.json"
    resp = client.get(url)
    resp.raise_for_status()
    data = resp.json()
    out: dict[str, str] = {}
    for item in data.values():
        t = str(item.get("ticker") or "").upper()
        cik = str(item.get("cik_str") or "").zfill(10)
        if t and cik:
            out[t] = cik
    return out


def _filings_for_cik(
    client: httpx.Client,
    ticker: str,
    cik: str,
    start: date,
    end: date,
    fetched: datetime,
) -> tuple[list[NewsDocument], SourceHealth]:
    url = f"https://data.sec.gov/submissions/CIK{cik}.json"
    resp = client.get(url)
    resp.raise_for_status()
    payload = resp.json()
    recent = (payload.get("filings") or {}).get("recent") or {}
    forms = recent.get("form") or []
    dates = recent.get("filingDate") or []
    accessions = recent.get("accessionNumber") or []
    primaries = recent.get("primaryDocument") or []
    docs: list[NewsDocument] = []
    wanted = {"8-K", "10-Q", "10-K", "6-K"}
    latest_pub: datetime | None = None
    for i, form in enumerate(forms):
        if form not in wanted:
            continue
        if i >= len(dates):
            break
        try:
            fday = date.fromisoformat(str(dates[i])[:10])
        except ValueError:
            continue
        if fday < start or fday > end:
            continue
        acc = accessions[i].replace("-", "") if i < len(accessions) else ""
        primary = primaries[i] if i < len(primaries) else ""
        filing_url = (
            f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/{primary}"
            if acc and primary
            else f"https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={cik}"
        )
        title = f"{ticker} SEC {form} filed {fday.isoformat()}"
        published = datetime(fday.year, fday.month, fday.day, tzinfo=timezone.utc)
        if latest_pub is None or published > latest_pub:
            latest_pub = published
        meta = {
            "ticker": ticker,
            "cik": cik,
            "form": form,
            "filingDate": fday.isoformat(),
        }
        summary = json.dumps(meta, ensure_ascii=False)
        excerpt = _fetch_primary_excerpt(client, filing_url) if filing_url.startswith(
            "https://www.sec.gov/Archives/"
        ) else ""
        content = excerpt or summary
        digest = hashlib.sha256(f"{filing_url}|{content[:500]}".encode()).hexdigest()
        docs.append(
            NewsDocument(
                title=title,
                summary=summary,
                content=content,
                content_excerpt=content[:800],
                url=filing_url,
                publisher="SEC EDGAR",
                published_at=published,
                fetched_at=fetched,
                language="en",
                source_id="sec_edgar",
                source_name="SEC EDGAR",
                source_tier="A",
                source_category="official_filing",
                document_type=DOC_TYPE_ANNOUNCEMENT,
                content_hash=digest,
                raw_metadata={**meta, "excerpt_chars": len(excerpt)},
                is_mock=False,
            )
        )
    return docs, SourceHealth(
        source_id=f"sec_edgar:{ticker}",
        ok=True,
        item_count=len(docs),
        http_status=resp.status_code,
        latest_published_at=latest_pub,
        checked_at=fetched,
    )


def _fetch_primary_excerpt(client: httpx.Client, filing_url: str) -> str:
    """Download primary filing HTML/text and keep CapEx/cash-flow biased excerpts."""
    cfg = load_optical_metrics_config()
    max_chars = max(2000, int(cfg.sec_excerpt.max_chars))
    keywords = [k.lower() for k in cfg.sec_excerpt.prefer_keywords] or [
        "capital expenditure",
        "capex",
    ]
    # Second pass: cash-flow PPE purchases (often holds prior-period columns).
    secondary_keywords = [
        "purchases of property and equipment",
        "purchase of property and equipment",
        "additions to property and equipment",
        "statements of cash flows",
        "cash used in investing",
    ]
    try:
        resp = client.get(filing_url)
        resp.raise_for_status()
        raw = resp.text or ""
    except Exception:  # noqa: BLE001
        return ""
    text = _WS_RE.sub(" ", _TAG_RE.sub(" ", raw)).strip()
    if not text:
        return ""
    low = text.lower()

    def _window_at(idx: int) -> str:
        cut_at = max(0, idx - 400)
        return text[cut_at : cut_at + max_chars].strip()

    primary = ""
    for kw in keywords:
        idx = low.find(kw)
        if idx >= 0:
            primary = _window_at(idx)
            break
    if not primary:
        primary = text[:max_chars].strip()

    secondary = ""
    # Prefer cash-flow table rows with parenthetical amounts (MSFT "Additions to PPE").
    table_row = re.search(
        r"(?:purchases?|additions)\s+to\s+property\s+and\s+equipment\s*"
        r"\(\s*[\d,]+(?:\.\d+)?\s*\)",
        low,
    )
    if table_row:
        secondary = _window_at(table_row.start())
    if not secondary:
        for kw in secondary_keywords:
            idx = low.find(kw)
            if idx >= 0:
                # Skip if already covered by the primary window.
                if primary and kw in primary.lower():
                    break
                secondary = _window_at(idx)
                break

    if secondary and secondary not in primary:
        # Cap total length ~2x max_chars while keeping both evidence windows.
        combined = f"{primary}\n\n---\n\n{secondary}"
        return combined[: max_chars * 2].strip()
    return primary
