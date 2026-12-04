"""SEC EDGAR submissions metadata — free API, requires identifiable User-Agent."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone

import httpx

from indusradar.collectors.base import Collector
from indusradar.collectors.documents import DOC_TYPE_ANNOUNCEMENT, DocumentAdapter
from indusradar.collectors.health import SourceHealth
from indusradar.config_loader import WatchlistConfig
from indusradar.schemas import NewsDocument

# Watchlist tickers we care about for CapEx / filings context.
DEFAULT_TICKERS = ("NVDA", "MSFT", "AMZN", "GOOGL", "META", "AMD", "AVGO")

# SEC Fair Access: identifiable product + contact email required.
SEC_UA = "indusRadar research bot contact@example.com"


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
        summary = json.dumps(
            {"ticker": ticker, "cik": cik, "form": form, "filingDate": fday.isoformat()},
            ensure_ascii=False,
        )
        digest = hashlib.sha256(filing_url.encode()).hexdigest()
        docs.append(
            NewsDocument(
                title=title,
                summary=summary,
                content=summary,
                content_excerpt=summary[:800],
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
                raw_metadata={"ticker": ticker, "cik": cik, "form": form},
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
