"""HTML / feed body extraction — soft-fail; never invent content."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Iterable

import httpx

from indusradar.schemas import NewsDocument

_SCRIPT_STYLE = re.compile(
    r"(?is)<(script|style|noscript|svg|iframe)[^>]*>.*?</\1>|<!(?:--.*?--|\[CDATA\[.*?\]\])>"
)
_TAG = re.compile(r"(?s)<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")
_BLANK = re.compile(r"\n{3,}")

UA = "indusRadar/0.1 (+local-research; contact: local)"


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._chunks: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        if tag.lower() in {"script", "style", "noscript", "svg", "iframe"}:
            self._skip += 1

    def handle_endtag(self, tag):
        if tag.lower() in {"script", "style", "noscript", "svg", "iframe"} and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if self._skip:
            return
        text = data.strip()
        if text:
            self._chunks.append(text)

    def text(self) -> str:
        return "\n".join(self._chunks)


def extract_html_body(html: str | None, *, max_chars: int = 20_000) -> str | None:
    """Strip tags / scripts and return plain text. None when empty."""
    if not html or not html.strip():
        return None
    cleaned = _SCRIPT_STYLE.sub(" ", html)
    parser = _TextExtractor()
    try:
        parser.feed(cleaned)
        text = parser.text()
    except Exception:  # noqa: BLE001
        text = _TAG.sub(" ", cleaned)
    text = _WS.sub(" ", text)
    text = _BLANK.sub("\n\n", text).strip()
    if not text:
        return None
    if len(text) > max_chars:
        return text[:max_chars] + "…"
    return text


def enrich_document_bodies(
    docs: Iterable[NewsDocument],
    *,
    client: httpx.Client | None = None,
    max_fetch: int = 20,
    timeout: float = 20.0,
) -> list[NewsDocument]:
    """Fill ``content`` / ``content_excerpt`` when missing.

    Prefers existing summary/HTML; optionally GETs article URL (soft-fail per URL).
    Does not invent body text.
    """
    own_client = client is None
    http = client or httpx.Client(
        timeout=timeout, follow_redirects=True, headers={"User-Agent": UA}
    )
    out: list[NewsDocument] = []
    fetched = 0
    try:
        for doc in docs:
            if doc.content:
                if not doc.content_excerpt:
                    doc.content_excerpt = doc.content[:800]
                out.append(doc)
                continue
            # Try summary / excerpt as HTML-ish feed payload first.
            from_feed = extract_html_body(doc.summary) or extract_html_body(doc.content_excerpt)
            if from_feed and len(from_feed) >= 80:
                doc.content = from_feed
                doc.content_excerpt = from_feed[:800]
                out.append(doc)
                continue
            if fetched >= max_fetch or not doc.url.startswith("http"):
                out.append(doc)
                continue
            try:
                resp = http.get(doc.url)
                resp.raise_for_status()
                body = extract_html_body(resp.text)
                fetched += 1
                if body:
                    doc.content = body
                    doc.content_excerpt = body[:800]
                    meta = dict(doc.raw_metadata or {})
                    meta["body_fetch_status"] = resp.status_code
                    doc.raw_metadata = meta
            except Exception as exc:  # noqa: BLE001 — soft-fail per URL
                meta = dict(doc.raw_metadata or {})
                meta["body_fetch_error"] = str(exc)[:200]
                doc.raw_metadata = meta
            out.append(doc)
    finally:
        if own_client:
            http.close()
    return out
