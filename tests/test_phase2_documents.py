"""Phase 2: body extract, URL/hash dedupe, reprint links, raw_documents persistence."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select

from indusradar.collectors.documents import (
    DOC_TYPE_ANNOUNCEMENT,
    DOC_TYPE_NEWS,
    DOC_TYPE_POLICY,
    DOC_TYPE_TENDER,
)
from indusradar.db.models import DocumentLinkRow, RawDocumentRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.deduplication.documents import (
    dedupe_documents,
    normalize_url,
    url_hash,
)
from indusradar.extract.body import extract_html_body
from indusradar.persist import persist_documents_with_dedupe
from indusradar.schemas import NewsDocument

ROOT = Path(__file__).resolve().parents[1]


def _doc(
    *,
    title: str,
    url: str,
    body: str | None = None,
    summary: str | None = None,
    source_id: str = "test_rss",
    document_type: str = DOC_TYPE_NEWS,
    published_at: datetime | None = None,
) -> NewsDocument:
    return NewsDocument(
        title=title,
        summary=summary,
        content=body,
        content_excerpt=(body[:80] if body else None),
        url=url,
        publisher="TestPub",
        published_at=published_at or datetime(2026, 12, 1, tzinfo=timezone.utc),
        fetched_at=datetime(2026, 12, 2, tzinfo=timezone.utc),
        language="en",
        source_id=source_id,
        source_name="Test",
        document_type=document_type,
        content_hash="pending",
        is_mock=False,
    )


def test_extract_html_body_strips_tags():
    html = "<html><script>evil()</script><body><p>Hello <b>GPU</b> world</p></body></html>"
    text = extract_html_body(html)
    assert text is not None
    assert "GPU" in text
    assert "evil" not in text
    assert extract_html_body("   ") is None
    assert extract_html_body(None) is None


def test_normalize_url_drops_tracking():
    a = normalize_url("https://WWW.Example.com/a/?utm_source=x&id=1#frag")
    b = normalize_url("https://example.com/a?id=1")
    assert a == b
    assert url_hash(a) == url_hash(b)


def test_dedupe_same_url_and_reprint_by_body():
    body = "NVIDIA announces new data center GPU roadmap with HBM support for AI clusters."
    d1 = _doc(title="GPU news", url="https://a.example/1", body=body)
    d2 = _doc(
        title="GPU news reprint",
        url="https://a.example/1?utm_source=twitter",
        body=body,
        published_at=datetime(2026, 12, 2, tzinfo=timezone.utc),
    )
    d3 = _doc(
        title="GPU news mirror",
        url="https://b.example/mirror",
        body=body,
        published_at=datetime(2026, 12, 3, tzinfo=timezone.utc),
    )
    unique, links = dedupe_documents([d1, d2, d3])
    assert len(unique) == 2  # same URL collapsed; mirror kept
    relations = {lnk["relation"] for lnk in links}
    assert "same_url" in relations
    assert "reprint_of" in relations
    mirror = next(d for d in unique if "b.example" in d.url)
    assert mirror.reprint_of_hash is not None


def test_persist_raw_documents_with_provenance(tmp_path):
    reset_engine_cache()
    url = f"sqlite+pysqlite:///{tmp_path / 'docs.db'}"
    init_db(url=url)
    body = "Official export control notice regarding advanced computing chips and tools."
    docs = [
        _doc(
            title="BIS notice",
            url="https://policy.example/bis/1",
            body=body,
            document_type=DOC_TYPE_POLICY,
            source_id="federal_register_bis",
        ),
        _doc(
            title="BIS notice reprint",
            url="https://media.example/reprint/bis-1",
            body=body,
            document_type=DOC_TYPE_NEWS,
            source_id="eetimes_rss",
            published_at=datetime(2026, 12, 4, tzinfo=timezone.utc),
        ),
    ]
    with get_session(url=url) as session:
        summary = persist_documents_with_dedupe(session, docs)
        assert summary["unique"] == 2
        assert summary["written"] == 2
        rows = list(session.scalars(select(RawDocumentRow)).all())
        assert len(rows) == 2
        for row in rows:
            assert row.url
            assert row.fetched_at is not None
            assert row.content_hash
            assert row.content and "export control" in row.content.lower()
        links = list(session.scalars(select(DocumentLinkRow)).all())
        assert any(l.relation == "reprint_of" for l in links)
        # Idempotent re-persist
        summary2 = persist_documents_with_dedupe(session, docs)
        assert summary2["written"] == 0
        assert session.scalar(select(RawDocumentRow)) is not None
    reset_engine_cache()


def test_document_type_constants():
    assert DOC_TYPE_NEWS == "news"
    assert DOC_TYPE_ANNOUNCEMENT == "announcement"
    assert DOC_TYPE_POLICY == "policy"
    assert DOC_TYPE_TENDER == "tender"


def test_cninfo_and_tender_adapters_soft_fail(monkeypatch):
    """Adapters must soft-fail on network errors — no mock content invented."""
    from indusradar.collectors.cninfo_announcements import CninfoAnnouncementsCollector
    from indusradar.collectors.tender_ccgp import TenderCcgpCollector
    from indusradar.config_loader import load_watchlist

    wl = load_watchlist(ROOT / "config" / "watchlist.yaml")

    class BoomClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            raise RuntimeError("network down")

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(
        "indusradar.collectors.cninfo_announcements.httpx.Client", BoomClient
    )
    cn = CninfoAnnouncementsCollector(stock_codes=("300308",))
    docs, health = cn.collect_documents(date(2026, 11, 1), date(2026, 12, 1), wl)
    assert docs == []
    assert health and health[0].ok is False
    assert all(d.is_mock is False for d in docs)

    class BoomGetClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, *a, **k):
            raise RuntimeError("ccgp down")

    monkeypatch.setattr(
        "indusradar.collectors.tender_ccgp.httpx.Client", BoomGetClient
    )
    td = TenderCcgpCollector(keywords=("半导体",))
    docs2, health2 = td.collect_documents(date(2026, 11, 1), date(2026, 12, 1), wl)
    assert docs2 == []
    assert any(not h.ok for h in health2)
