"""Persist collector outputs into SQLite."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.collectors.health import SourceHealth
from indusradar.db.models import (
    DocumentLinkRow,
    MacroObservationRow,
    MarketObservationRow,
    RawDocumentRow,
    SourceHealthRow,
)
from indusradar.deduplication.documents import assign_document_hashes, dedupe_documents
from indusradar.schemas import MacroObservation, MarketObservation, NewsDocument


def upsert_market_observations(session: Session, rows: list[MarketObservation]) -> int:
    written = 0
    for obs in rows:
        existing = session.scalar(
            select(MarketObservationRow).where(
                MarketObservationRow.symbol == obs.symbol,
                MarketObservationRow.market == obs.market,
                MarketObservationRow.trade_date == obs.trade_date,
                MarketObservationRow.provider == obs.provider,
            )
        )
        if existing:
            existing.open = obs.open
            existing.high = obs.high
            existing.low = obs.low
            existing.close = obs.close
            existing.previous_close = obs.previous_close
            existing.return_1d = obs.return_1d
            existing.pct_change = obs.pct_change
            existing.volume = obs.volume
            existing.fetched_at = obs.fetched_at
            existing.is_partial = obs.is_partial
            existing.is_mock = obs.is_mock
            existing.source_id = obs.source_id
            existing.source_url = obs.source_url
            existing.data_status = obs.data_status
            existing.constituent_coverage = obs.constituent_coverage
            existing.methodology_version = obs.methodology_version
        else:
            session.add(
                MarketObservationRow(
                    symbol=obs.symbol,
                    display_name=obs.display_name,
                    market=obs.market,
                    trade_date=obs.trade_date,
                    timezone=obs.timezone,
                    open=obs.open,
                    high=obs.high,
                    low=obs.low,
                    close=obs.close,
                    previous_close=obs.previous_close,
                    return_1d=obs.return_1d,
                    pct_change=obs.pct_change,
                    volume=obs.volume,
                    currency=obs.currency,
                    provider=obs.provider,
                    source_id=obs.source_id,
                    source_url=obs.source_url,
                    fetched_at=obs.fetched_at,
                    is_delayed=obs.is_delayed,
                    is_partial=obs.is_partial,
                    is_mock=obs.is_mock,
                    data_status=obs.data_status,
                    constituent_coverage=obs.constituent_coverage,
                    methodology_version=obs.methodology_version,
                )
            )
            written += 1
    session.flush()
    return written


def upsert_macro_observations(session: Session, rows: list[MacroObservation]) -> int:
    written = 0
    for obs in rows:
        existing = session.scalar(
            select(MacroObservationRow).where(
                MacroObservationRow.series_id == obs.series_id,
                MacroObservationRow.observation_date == obs.observation_date,
                MacroObservationRow.provider == obs.provider,
            )
        )
        if existing:
            existing.value = obs.value
            existing.fetched_at = obs.fetched_at
            existing.notes = obs.notes
            continue
        session.add(
            MacroObservationRow(
                series_id=obs.series_id,
                name=obs.name,
                observation_date=obs.observation_date,
                value=obs.value,
                unit=obs.unit,
                frequency=obs.frequency,
                provider=obs.provider,
                source_id=obs.source_id,
                source_url=obs.source_url,
                fetched_at=obs.fetched_at,
                notes=obs.notes,
            )
        )
        written += 1
    session.flush()
    return written


def upsert_news_documents(session: Session, docs: list[NewsDocument]) -> int:
    """Persist raw documents with URL/time provenance. Caller may pre-dedupe."""
    assign_document_hashes(docs)
    written = 0
    for doc in docs:
        assert doc.content_hash
        assert doc.url
        existing = session.scalar(
            select(RawDocumentRow).where(RawDocumentRow.content_hash == doc.content_hash)
        )
        if existing is None and doc.url_hash:
            existing = session.scalar(
                select(RawDocumentRow).where(RawDocumentRow.url_hash == doc.url_hash)
            )
        meta_json = json.dumps(doc.raw_metadata or {}, ensure_ascii=False)
        if existing:
            existing.title = doc.title
            existing.summary = doc.summary
            existing.content = doc.content or existing.content
            existing.fetched_at = doc.fetched_at
            existing.published_at = doc.published_at or existing.published_at
            existing.source_name = doc.source_name or existing.source_name
            existing.document_type = doc.document_type or existing.document_type
            existing.url_hash = doc.url_hash or existing.url_hash
            existing.body_hash = doc.body_hash or existing.body_hash
            existing.reprint_of_hash = doc.reprint_of_hash or existing.reprint_of_hash
            existing.raw_metadata_json = meta_json
            continue
        session.add(
            RawDocumentRow(
                title=doc.title,
                summary=doc.summary,
                content=doc.content,
                url=doc.url,
                publisher=doc.publisher,
                published_at=doc.published_at,
                fetched_at=doc.fetched_at,
                language=doc.language,
                source_id=doc.source_id,
                source_name=doc.source_name or doc.publisher,
                source_tier=str(doc.source_tier),
                source_category=doc.source_category,
                document_type=doc.document_type,
                content_hash=doc.content_hash,
                url_hash=doc.url_hash,
                body_hash=doc.body_hash,
                reprint_of_hash=doc.reprint_of_hash,
                raw_metadata_json=meta_json,
                is_mock=doc.is_mock,
            )
        )
        written += 1
    session.flush()
    return written


def persist_documents_with_dedupe(
    session: Session, docs: list[NewsDocument]
) -> dict[str, int]:
    """Dedupe → upsert raw_documents → store reprint/source links."""
    unique, links = dedupe_documents(list(docs))
    written = upsert_news_documents(session, unique)
    link_written = upsert_document_links(session, links)
    return {
        "input": len(docs),
        "unique": len(unique),
        "written": written,
        "links": link_written,
    }


def upsert_document_links(session: Session, links: list[dict[str, str]]) -> int:
    written = 0
    now = datetime.now(timezone.utc)
    for link in links:
        frm = link["from_content_hash"]
        to = link["to_content_hash"]
        rel = link["relation"]
        if frm == to and rel == "same_url":
            continue
        existing = session.scalar(
            select(DocumentLinkRow).where(
                DocumentLinkRow.from_content_hash == frm,
                DocumentLinkRow.to_content_hash == to,
                DocumentLinkRow.relation == rel,
            )
        )
        if existing:
            continue
        session.add(
            DocumentLinkRow(
                from_content_hash=frm,
                to_content_hash=to,
                relation=rel,
                created_at=now,
            )
        )
        written += 1
    session.flush()
    return written


def upsert_source_health(session: Session, rows: list[SourceHealth]) -> int:
    written = 0
    now = datetime.now(timezone.utc)
    for h in rows:
        existing = session.scalar(
            select(SourceHealthRow).where(SourceHealthRow.source_id == h.source_id)
        )
        checked = h.checked_at or now
        if existing:
            existing.ok = h.ok
            existing.item_count = h.item_count
            existing.http_status = h.http_status
            existing.error = h.error
            existing.latest_published_at = h.latest_published_at
            existing.checked_at = checked
        else:
            session.add(
                SourceHealthRow(
                    source_id=h.source_id,
                    ok=h.ok,
                    item_count=h.item_count,
                    http_status=h.http_status,
                    error=h.error,
                    latest_published_at=h.latest_published_at,
                    checked_at=checked,
                )
            )
            written += 1
    session.flush()
    return written
