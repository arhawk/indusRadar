from datetime import date, datetime, timezone

from indusradar.schemas import EvidenceLevel, MarketObservation, NewsDocument


def test_market_observation_roundtrip():
    obs = MarketObservation(
        symbol="NVDA",
        market="US",
        trade_date=date(2026, 12, 1),
        timezone="America/New_York",
        close=140.0,
        previous_close=130.0,
        return_1d=round((140.0 - 130.0) / 130.0, 6),
        data_status="available",
        provider="mock",
        source_id="mock_market",
        fetched_at=datetime.now(timezone.utc),
        is_mock=True,
    )
    assert obs.model_dump()["symbol"] == "NVDA"
    assert obs.is_mock is True
    assert obs.previous_close == 130.0
    assert obs.data_status == "available"


def test_news_document_evidence_default():
    doc = NewsDocument(
        title="t",
        url="https://example.invalid/x",
        publisher="p",
        fetched_at=datetime.now(timezone.utc),
        source_id="mock_news",
        source_tier=EvidenceLevel.E,
        is_mock=True,
    )
    assert doc.source_tier == EvidenceLevel.E
