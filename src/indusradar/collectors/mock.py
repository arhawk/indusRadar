"""Offline mock collectors — explicitly labeled; never presented as live market data."""

from __future__ import annotations

import hashlib
from datetime import date, datetime, timedelta, timezone

from indusradar.collectors.base import Collector
from indusradar.config_loader import WatchlistConfig
from indusradar.schemas import MarketObservation, NewsDocument

_MOCK_BASE_PRICES = {
    "NVDA": 140.0,
    "AMD": 160.0,
    "AVGO": 180.0,
    "MSFT": 420.0,
    "AMZN": 190.0,
    "GOOGL": 175.0,
    "META": 520.0,
}


class MockMarketCollector(Collector[MarketObservation]):
    source_id = "mock_market"

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[MarketObservation]:
        equities = config.enabled_equities()
        out: list[MarketObservation] = []
        day = start
        fetched = datetime.now(timezone.utc)
        while day <= end:
            if day.weekday() < 5:
                for eq in equities:
                    if eq.market != "US":
                        continue
                    base = _MOCK_BASE_PRICES.get(eq.symbol, 100.0)
                    # Deterministic pseudo move from symbol+date (not real market data).
                    seed = int(hashlib.sha256(f"{eq.symbol}:{day.isoformat()}".encode()).hexdigest()[:6], 16)
                    pct = ((seed % 401) - 200) / 10000.0  # -2.00% .. +2.00%
                    close = round(base * (1 + pct), 2)
                    out.append(
                        MarketObservation(
                            symbol=eq.symbol,
                            display_name=eq.name,
                            market=eq.market,
                            trade_date=day,
                            timezone="America/New_York",
                            open=round(close * 0.995, 2),
                            high=round(close * 1.01, 2),
                            low=round(close * 0.99, 2),
                            close=close,
                            pct_change=round(pct * 100, 2),
                            volume=1_000_000 + (seed % 500_000),
                            currency="USD",
                            unit="share",
                            provider="mock",
                            source_id=self.source_id,
                            source_url=None,
                            fetched_at=fetched,
                            is_delayed=False,
                            is_partial=False,
                            is_mock=True,
                        )
                    )
            day += timedelta(days=1)
        return out


class MockNewsCollector(Collector[NewsDocument]):
    source_id = "mock_news"

    def collect(self, start: date, end: date, config: WatchlistConfig) -> list[NewsDocument]:
        fetched = datetime.now(timezone.utc)
        topics = [t.id for t in config.topics] or ["ai_compute"]
        headlines = [
            ("云厂商资本开支展望引发算力链关注", "ai_compute"),
            ("光模块 800G 出货节奏成市场焦点", "optical"),
            ("先进封装产能紧张传言待核实", "hbm_packaging"),
        ]
        docs: list[NewsDocument] = []
        for i, (title, topic) in enumerate(headlines):
            if topic not in topics and topics:
                topic = topics[i % len(topics)]
            url = f"https://example.invalid/mock/news/{start.isoformat()}/{i}"
            digest = hashlib.sha256(url.encode()).hexdigest()
            docs.append(
                NewsDocument(
                    title=title,
                    summary="【mock】示例新闻，仅用于离线联调，非真实报道。",
                    content_excerpt="暂无可靠公开数据以外的正文；此为 Phase 0 mock。",
                    content="【mock】示例新闻，仅用于离线联调，非真实报道。",
                    url=url,
                    publisher="indusRadar Mock",
                    published_at=datetime.combine(end, datetime.min.time(), tzinfo=timezone.utc),
                    fetched_at=fetched,
                    language="zh",
                    source_id=self.source_id,
                    source_name="Mock News",
                    source_tier="E",
                    source_category="professional_media",
                    document_type="news",
                    topics=[topic],
                    content_hash=digest,
                    is_mock=True,
                )
            )
        return docs
