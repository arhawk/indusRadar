from datetime import date
from pathlib import Path

from sqlalchemy import func, select

from indusradar.collectors.mock import MockMarketCollector, MockNewsCollector
from indusradar.config_loader import load_watchlist
from indusradar.db.models import MarketObservationRow, RawDocumentRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.persist import upsert_market_observations, upsert_news_documents

ROOT = Path(__file__).resolve().parents[1]


def test_mock_roundtrip(tmp_path):
    reset_engine_cache()
    url = f"sqlite+pysqlite:///{tmp_path / 'test.db'}"
    init_db(url=url)
    wl = load_watchlist(ROOT / "config" / "watchlist.yaml")
    day = date(2026, 12, 1)  # Monday
    market = MockMarketCollector().collect(day, day, wl)
    news = MockNewsCollector().collect(day, day, wl)
    assert market
    assert all(m.is_mock for m in market)
    assert news

    with get_session(url=url) as session:
        upsert_market_observations(session, market)
        upsert_news_documents(session, news)
        n_m = session.scalar(select(func.count()).select_from(MarketObservationRow))
        n_n = session.scalar(select(func.count()).select_from(RawDocumentRow))
        assert n_m == len(market)
        assert n_n == len(news)

        # idempotent upsert by unique keys
        upsert_market_observations(session, market)
        upsert_news_documents(session, news)
        n_m2 = session.scalar(select(func.count()).select_from(MarketObservationRow))
        n_n2 = session.scalar(select(func.count()).select_from(RawDocumentRow))
        assert n_m2 == n_m
        assert n_n2 == n_n

    reset_engine_cache()
