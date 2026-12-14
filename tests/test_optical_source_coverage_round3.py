"""Round-3: parent health, CapEx table-scale/prior, doc-layer 1.6T/cut hits."""

from __future__ import annotations

from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch

from sqlalchemy import select

from indusradar.collectors.official_policy import OfficialPolicyCollector
from indusradar.collectors.rss_news import RSSNewsCollector
from indusradar.config_loader import SourceConfig, SourcesFile
from indusradar.db.models import CapexObservationRow, RawDocumentRow, SourceHealthRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.optical_metrics.capex_calc import extract_capex_from_text, upsert_capex_rows, capex_slot
from indusradar.optical_metrics.cut_order_windows import cut_order_window_slot
from indusradar.optical_metrics.orders_1p6t import orders_1p6t_slot
from indusradar.optical_metrics.quality import source_health_snapshot
from indusradar.settings import Settings


def _settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'r3.db'}",
        jev_api_key="",
        llm_api_key="",
    )


def _mark_sources_ok(session, source_ids: list[str], *, ok: bool = True) -> None:
    now = datetime.now(timezone.utc)
    for sid in source_ids:
        session.add(
            SourceHealthRow(
                source_id=sid,
                ok=ok,
                item_count=3 if ok else 0,
                error=None if ok else "fail",
                checked_at=now,
            )
        )


def test_rss_parent_health_and_prefixed_children() -> None:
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
        ]
    )
    good_xml = """<?xml version="1.0"?>
    <rss version="2.0"><channel><title>g</title>
    <item><title>Hello Chip</title><link>https://example.com/a</link>
    <pubDate>Mon, 01 Dec 2026 10:00:00 GMT</pubDate>
    <description>x</description></item></channel></rss>"""

    class Resp:
        status_code = 200
        text = good_xml

        def raise_for_status(self):
            return None

    collector = RSSNewsCollector(sources)
    with patch("indusradar.collectors.rss_news.httpx.Client") as client_cls:
        client = MagicMock()
        client.__enter__.return_value = client
        client.__exit__.return_value = False
        client.get.return_value = Resp()
        client_cls.return_value = client
        docs, health = collector.collect_with_health(
            date(2026, 11, 28), date(2026, 12, 2), config=None  # type: ignore[arg-type]
        )
    by_id = {h.source_id: h for h in health}
    assert by_id["rss_news"].ok is True
    assert by_id["rss_news"].item_count == len(docs)
    assert by_id["rss_news:good_rss"].ok is True


def test_official_policy_parent_health() -> None:
    fetched = datetime.now(timezone.utc)

    def fake_endpoint(client, start, end, fetched_at):
        from indusradar.collectors.health import SourceHealth

        return [], SourceHealth(
            source_id="federal_register_bis",
            ok=True,
            item_count=2,
            checked_at=fetched_at,
        )

    with patch(
        "indusradar.collectors.official_policy._federal_register_bis", fake_endpoint
    ), patch(
        "indusradar.collectors.official_policy._bis_news_updates", fake_endpoint
    ), patch(
        "indusradar.collectors.official_policy._miit_electronics_policy", fake_endpoint
    ), patch("indusradar.collectors.official_policy.httpx.Client") as client_cls:
        client = MagicMock()
        client.__enter__.return_value = client
        client.__exit__.return_value = False
        client_cls.return_value = client
        docs, health = OfficialPolicyCollector().collect_with_health(
            date(2026, 12, 1), date(2026, 12, 14)
        )
    del docs, fetched
    by_id = {h.source_id: h for h in health}
    assert by_id["official_policy"].ok is True
    assert by_id["official_policy:federal_register_bis"].ok is True
    assert "federal_register_bis" not in by_id  # must be prefixed


def test_parent_health_unblocks_complete_gate(tmp_path) -> None:
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 14)
    with get_session(settings) as session:
        _mark_sources_ok(
            session,
            ["rss_news", "cninfo_filings", "sec_edgar", "company_ir", "official_policy"],
            ok=True,
        )
        succeeded, failed, status = source_health_snapshot(
            session,
            ["rss_news", "cninfo_filings", "sec_edgar", "company_ir", "official_policy"],
        )
        assert status == "COMPLETE"
        assert not failed
        assert set(succeeded) == {
            "rss_news",
            "cninfo_filings",
            "sec_edgar",
            "company_ir",
            "official_policy",
        }
        cut = cut_order_window_slot(session, as_of=day)
        assert cut["collection_status"] == "COMPLETE"
        assert cut["evidence_status"] == "NOT_FOUND"
        assert cut["data_status"] == "NOT_AVAILABLE"
        assert cut["status"] == "NOT_AVAILABLE"
        assert cut["collection_run"]["sources_checked_at"]
        assert cut["collection_run"]["sources"]["rss_news"]["ok"] is True
        assert cut["collection_run"]["sources"]["official_policy"]["ok"] is True
    reset_engine_cache()


def test_capex_table_header_millions_and_same_doc_prior() -> None:
    text = (
        "Condensed Consolidated Statements of Cash Flows "
        "(in millions) "
        "Year ended December 31, 2025. "
        "Purchases of property and equipment $12,450 compared to $9,100 in the prior year."
    )
    rows, rejected = extract_capex_from_text(
        text,
        ticker="AMZN",
        source_id="sec_edgar",
        document_id="amzn10k",
        period_fallback="FY2025",
    )
    assert rejected == 0
    assert any(r.extraction_method == "regex_table_header_scale" for r in rows)
    current = [r for r in rows if r.period == "FY2025"]
    prior = [r for r in rows if r.period == "FY2024"]
    assert current
    assert current[0].reported_unit == "USD_million"
    assert abs(current[0].value - 12.45) < 1e-6
    assert prior
    assert abs(prior[0].value - 9.1) < 1e-6


def test_capex_yoy_after_same_doc_prior(tmp_path) -> None:
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    text = (
        "For fiscal year 2025, cash capital expenditures were $12.5 billion "
        "compared to $10.0 billion in the prior year."
    )
    rows, _ = extract_capex_from_text(
        text,
        ticker="MSFT",
        source_id="sec_edgar",
        document_id="msft1",
        period_fallback="FY2025",
    )
    assert len(rows) >= 2
    assert all(r.account_type == "CASH_CAPEX" for r in rows)
    with get_session(settings) as session:
        _mark_sources_ok(session, ["sec_edgar", "company_ir"], ok=True)
        upsert_capex_rows(session, rows, methodology_version="1.2")
        stored = list(session.scalars(select(CapexObservationRow)).all())
        cur = next(r for r in stored if r.period == "FY2025")
        assert cur.change_status in {"CHANGED", "UNCHANGED"}
        assert cur.yoy_change is not None
        slot = capex_slot(session, as_of="2026-12-14")
        # UNVERIFIED cash sits in pending, not formal VERIFIED zone.
        assert slot["pending_verification"] or slot["items"]
        assert slot["change_status"] == "UNDETERMINED"
    reset_engine_cache()


def test_orders_document_hits_count_as_evidence(tmp_path) -> None:
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 14)
    now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        _mark_sources_ok(
            session,
            ["rss_news", "cninfo_filings", "company_ir", "sec_edgar"],
            ok=True,
        )
        session.add(
            RawDocumentRow(
                title="Innolight 1.6T optical module customer validation update",
                summary="sampling and qualification with hyperscaler",
                content="Innolight 1.6T modules entered customer validation.",
                url="https://example.test/16t",
                publisher="rss",
                published_at=now,
                fetched_at=now,
                source_id="eetimes_rss",
                source_tier="C",
                document_type="news",
                content_hash="r316t1",
                url_hash="r316t1",
                raw_metadata_json="{}",
                is_mock=False,
            )
        )
        # Negative: $1.6 trillion / meta-optics must not count as 1.6T evidence.
        session.add(
            RawDocumentRow(
                title="Why Materials Will Decide the Next Chip Era",
                summary="revenue to reach $1.6 trillion; meta-optics packaging",
                content="Merck shaping the era with meta-optics.",
                url="https://example.test/false16t",
                publisher="rss",
                published_at=now,
                fetched_at=now,
                source_id="eetimes_rss",
                source_tier="C",
                document_type="news",
                content_hash="r316t_false",
                url_hash="r316t_false",
                raw_metadata_json="{}",
                is_mock=False,
            )
        )
        slot = orders_1p6t_slot(session, as_of=day)
        assert slot["search"]["document_hits_n"] == 1
        assert slot["document_hits"][0]["title"].startswith("Innolight")
        assert slot["has_document_context"] is True
        assert slot["has_structured_evidence"] is False
        assert slot["has_new_evidence"] is False  # structured only
        assert slot["collection_status"] == "COMPLETE"
        assert slot["evidence_status"] != "AVAILABLE"
        assert slot["data_status"] == "NOT_AVAILABLE"
    reset_engine_cache()


def test_cut_document_hits_and_not_found_gate(tmp_path) -> None:
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 14)
    now = datetime(2026, 12, 13, 8, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        _mark_sources_ok(
            session,
            ["rss_news", "cninfo_filings", "sec_edgar", "company_ir", "official_policy"],
            ok=True,
        )
        session.add(
            RawDocumentRow(
                title="BIS notice on supply chain delay and order cut risks",
                summary="cut order discussion in policy context",
                content="potential push out and cut order for certain exports",
                url="https://example.test/bis-cut",
                publisher="bis",
                published_at=now,
                fetched_at=now,
                source_id="official_policy",
                source_tier="A",
                document_type="policy",
                content_hash="r3cut1",
                url_hash="r3cut1",
                raw_metadata_json="{}",
                is_mock=False,
            )
        )
        slot = cut_order_window_slot(session, as_of=day)
        assert slot["collection_run"]["document_hits_n"] >= 1
        assert slot["has_document_context"] is True
        assert slot["has_new_evidence"] is False  # no structured events
        assert slot["evidence_status"] == "UNKNOWN"
        assert slot["data_status"] == "NOT_AVAILABLE"
        assert "sources_checked_at" in slot["collection_run"]
    reset_engine_cache()
