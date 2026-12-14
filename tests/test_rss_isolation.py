"""RSS per-feed isolation — one bad feed must not drop others."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

from indusradar.collectors.rss_news import RSSNewsCollector
from indusradar.config_loader import SourceConfig, SourcesFile


def test_rss_isolates_failing_feed() -> None:
    sources = SourcesFile(
        sources=[
            SourceConfig(
                source_id="good_rss",
                name="good",
                source_type="rss",
                access_method="rss",
                base_url="https://example.com/good.xml",
                enabled=True,
                evidence_tier_default="C",
            ),
            SourceConfig(
                source_id="bad_rss",
                name="bad",
                source_type="rss",
                access_method="rss",
                base_url="https://example.com/bad.xml",
                enabled=True,
                evidence_tier_default="C",
            ),
        ]
    )
    good_xml = """<?xml version="1.0"?>
    <rss version="2.0"><channel><title>g</title>
    <item><title>Hello Chip</title><link>https://example.com/a</link>
    <pubDate>Mon, 01 Dec 2026 10:00:00 GMT</pubDate>
    <description>x</description></item></channel></rss>"""

    class Resp:
        def __init__(self, text: str, status: int = 200):
            self.text = text
            self.status_code = status

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

    def fake_get(url, *a, **k):
        if "bad" in url:
            raise RuntimeError("boom")
        return Resp(good_xml)

    collector = RSSNewsCollector(sources)
    with patch("indusradar.collectors.rss_news.httpx.Client") as client_cls:
        client = MagicMock()
        client.__enter__.return_value = client
        client.__exit__.return_value = False
        client.get.side_effect = fake_get
        client_cls.return_value = client
        docs, health = collector.collect_with_health(
            date(2026, 11, 28), date(2026, 12, 2), config=None  # type: ignore[arg-type]
        )
    assert any(d.title == "Hello Chip" for d in docs)
    by_id = {h.source_id: h for h in health}
    assert by_id["rss_news"].ok is True
    assert by_id["rss_news"].item_count == len(docs)
    assert by_id["rss_news:good_rss"].ok is True
    assert by_id["rss_news:bad_rss"].ok is False
