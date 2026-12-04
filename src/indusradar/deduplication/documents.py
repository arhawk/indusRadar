"""URL + content-hash dedupe and reprint source graph helpers.

Row identity is URL-based (``content_hash == url_hash``) so each URL can be stored.
``body_hash`` links reprints of the same story across URLs.
"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from indusradar.schemas import NewsDocument

_TRACKING_KEYS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
}
_WS = re.compile(r"\s+")


def normalize_url(url: str) -> str:
    """Canonicalize URL for dedupe: lower host, drop fragment/tracking query keys."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = parts.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    query_pairs = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_KEYS
    ]
    query = urlencode(sorted(query_pairs), doseq=True)
    return urlunsplit((scheme, netloc, path, query, ""))


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def url_hash(url: str) -> str:
    return _sha(normalize_url(url) or url.strip())


def normalize_body(text: str) -> str:
    return _WS.sub(" ", (text or "").strip().lower())


def body_hash(title: str, body: str | None, summary: str | None = None) -> str | None:
    """Fingerprint from body (preferred) or title+summary. None when too thin."""
    payload = normalize_body(body or "")
    if len(payload) < 40:
        thin = normalize_body(f"{title}\n{summary or ''}")
        if len(thin) < 20:
            return None
        payload = thin
    return _sha(payload)


def assign_document_hashes(docs: list[NewsDocument]) -> list[NewsDocument]:
    """Fill url_hash / body_hash / content_hash. content_hash == url_hash (row id)."""
    for doc in docs:
        uh = url_hash(doc.url)
        doc.url_hash = uh
        doc.body_hash = body_hash(doc.title, doc.content, doc.summary)
        # Primary row key remains URL-derived so each URL can persist under uq_raw_content_hash.
        doc.content_hash = uh
    return docs


def dedupe_documents(docs: list[NewsDocument]) -> tuple[list[NewsDocument], list[dict[str, str]]]:
    """Dedupe exact URL duplicates; link cross-URL reprints via body_hash.

    Returns (unique_docs, links) where each link is
    ``{from_content_hash, to_content_hash, relation}``.
    """
    assign_document_hashes(docs)
    ordered = sorted(
        docs,
        key=lambda d: (
            d.published_at.timestamp() if d.published_at else float("inf"),
            d.fetched_at.timestamp() if d.fetched_at else float("inf"),
            d.url,
        ),
    )
    by_url: dict[str, NewsDocument] = {}
    unique: list[NewsDocument] = []
    links: list[dict[str, str]] = []

    for doc in ordered:
        assert doc.content_hash and doc.url_hash
        if doc.url_hash in by_url:
            canon = by_url[doc.url_hash]
            doc.reprint_of_hash = canon.content_hash
            links.append(
                {
                    "from_content_hash": doc.content_hash,
                    "to_content_hash": canon.content_hash,
                    "relation": "same_url",
                }
            )
            continue
        by_url[doc.url_hash] = doc
        unique.append(doc)

    # Cross-URL reprints: shared body fingerprint → later points at earliest.
    by_body: dict[str, NewsDocument] = {}
    for doc in unique:
        if not doc.body_hash:
            continue
        if doc.body_hash in by_body:
            canon = by_body[doc.body_hash]
            if canon.content_hash != doc.content_hash:
                doc.reprint_of_hash = canon.content_hash
                links.append(
                    {
                        "from_content_hash": doc.content_hash,
                        "to_content_hash": canon.content_hash,
                        "relation": "reprint_of",
                    }
                )
        else:
            by_body[doc.body_hash] = doc

    return unique, links
