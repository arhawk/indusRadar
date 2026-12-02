"""Persist collector outputs into SQLite."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import MacroObservationRow, MarketObservationRow, RawDocumentRow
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
            existing.close = obs.close
            existing.pct_change = obs.pct_change
            existing.volume = obs.volume
            existing.fetched_at = obs.fetched_at
            existing.is_mock = obs.is_mock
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
    written = 0
    for doc in docs:
        assert doc.content_hash
        existing = session.scalar(
            select(RawDocumentRow).where(RawDocumentRow.content_hash == doc.content_hash)
        )
        if existing:
            existing.title = doc.title
            existing.summary = doc.summary
            existing.fetched_at = doc.fetched_at
            continue
        session.add(
            RawDocumentRow(
                title=doc.title,
                summary=doc.summary,
                url=doc.url,
                publisher=doc.publisher,
                published_at=doc.published_at,
                fetched_at=doc.fetched_at,
                language=doc.language,
                source_id=doc.source_id,
                source_tier=str(doc.source_tier),
                source_category=doc.source_category,
                content_hash=doc.content_hash,
                is_mock=doc.is_mock,
            )
        )
        written += 1
    session.flush()
    return written
