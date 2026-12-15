"""Optical metrics MVP: quote groups, CapEx YoY/QoQ, cut windows, raw survival."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from indusradar.db.models import (
    CapexObservationRow,
    EventRow,
    OpticalPriceObservationRow,
    RawDocumentRow,
    SourceHealthRow,
)
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.industry_hard import compute_industry_hard, hard_field_slot, FIELD_OPTICAL_800G
from indusradar.optical_metrics.capex_calc import ParsedCapex, extract_capex_from_text, upsert_capex_rows
from indusradar.optical_metrics.cut_order_windows import cut_order_window_slot
from indusradar.optical_metrics.orders_1p6t import orders_1p6t_slot
from indusradar.optical_metrics.quote_calc import (
    ParsedQuote,
    group_quote_stats,
    parse_optical_quotes_from_text,
    upsert_optical_prices,
)
from indusradar.reports.daily_slots import industry_section
from indusradar.settings import Settings


def _settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'optical.db'}",
        jev_api_key="",
        llm_api_key="",
    )


def test_parse_quote_and_group_no_cross_average():
    text = "Industry note: 800G ASP of $450; another 800G ASP $380 for volume."
    qs = parse_optical_quotes_from_text(
        text,
        quote_date=date(2026, 12, 1),
        source_id="test_press",
        document_id="doc1",
    )
    assert len(qs) >= 1
    assert all(q.product_spec.startswith("800") for q in qs)
    # Different channels/volumes must not be force-averaged in group_quote_stats keys.
    mixed = [
        ParsedQuote(
            product_spec="800G",
            channel="asp_press",
            volume_bucket="unknown",
            price=450,
            currency="USD",
            unit="USD/module",
            quote_date=date(2026, 12, 1),
            quote_quality="press",
            source_id="a",
            document_id="1",
            source_url=None,
            notes="",
        ),
        ParsedQuote(
            product_spec="800G",
            channel="contract",
            volume_bucket="volume",
            price=300,
            currency="USD",
            unit="USD/module",
            quote_date=date(2026, 12, 1),
            quote_quality="press",
            source_id="b",
            document_id="2",
            source_url=None,
            notes="",
        ),
    ]
    stats = group_quote_stats(mixed)
    assert len(stats) == 2
    assert {s["median"] for s in stats} == {450, 300}


def test_comparable_change_same_group_only(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    with get_session(settings) as session:
        # Known trade_terms + region required for continuous comparable change%.
        q1 = ParsedQuote(
            product_spec="800G",
            channel="asp_press",
            volume_bucket="volume",
            price=500,
            currency="USD",
            unit="USD/module",
            quote_date=date(2026, 11, 1),
            quote_quality="press",
            source_id="press",
            document_id="d1",
            source_url="https://example.test/1",
            notes="",
            quote_type="asp_press",
            region="US",
            trade_terms="FOB",
        )
        q2 = ParsedQuote(
            product_spec="800G",
            channel="asp_press",
            volume_bucket="volume",
            price=450,
            currency="USD",
            unit="USD/module",
            quote_date=date(2026, 12, 1),
            quote_quality="press",
            source_id="press",
            document_id="d2",
            source_url="https://example.test/2",
            notes="",
            quote_type="asp_press",
            region="US",
            trade_terms="FOB",
        )
        upsert_optical_prices(session, [q1, q2], methodology_version="1.3")
        rows = list(session.scalars(select(OpticalPriceObservationRow)).all())
        assert len(rows) == 2
        latest = max(rows, key=lambda r: r.quote_date)
        assert latest.previous_price == 500
        assert latest.price_change_pct is not None
        assert abs(latest.price_change_pct - (-10.0)) < 1e-6
        slot = hard_field_slot(session, FIELD_OPTICAL_800G, as_of=date(2026, 12, 1))
        assert slot["status"] == "available"
        assert slot["change_status"] == "CHANGED"
        assert slot["price_change_pct"] is not None
        assert slot["trade_terms"] == "FOB"
    reset_engine_cache()


def test_capex_yoy_qoq(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    text = "For the quarter, capital expenditures were $15.0 billion."
    parsed_live, rejected = extract_capex_from_text(
        text, ticker="MSFT", source_id="sec_edgar", document_id="secx", period_fallback="2025Q1"
    )
    assert parsed_live
    assert rejected >= 0
    with get_session(settings) as session:
        def _pc(period: str, value: float, doc: str) -> ParsedCapex:
            return ParsedCapex(
                ticker="MSFT",
                company="Microsoft",
                period=period,
                period_type="quarter",
                fiscal_period=period,
                metric_kind="total_capex",
                value=value,
                unit="USD_billions",
                currency="USD",
                reported_value=value,
                reported_unit="USD_billion",
                capex_definition="test",
                includes_finance_leases="unknown",
                management_guidance=None,
                source_id="sec_edgar",
                document_id=doc,
                source_url=None,
                evidence_grade="E1",
                excerpt="cash capital expenditures",
                source_excerpt="cash capital expenditures",
                extraction_method="test",
                data_status="available",
                account_label_raw="cash capital expenditures",
                account_type="CASH_CAPEX",
                verification_status="UNVERIFIED",
                evidence_status="AVAILABLE",
            )

        prior = _pc("2024Q1", 10.0, "sec0")
        cur = _pc("2025Q1", 15.0, "sec1")
        upsert_capex_rows(session, [prior, cur], methodology_version="1.0")
        rows = list(
            session.scalars(
                select(CapexObservationRow).where(CapexObservationRow.period == "2025Q1")
            ).all()
        )
        assert rows
        assert rows[0].yoy_change is not None
        assert abs(rows[0].yoy_change - 50.0) < 1e-6
    reset_engine_cache()


def test_cut_window_incomplete_not_not_found(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 11)
    now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        session.add(
            SourceHealthRow(
                source_id="rss_news",
                ok=False,
                item_count=0,
                error="timeout",
                checked_at=now,
            )
        )
        # One failed + others missing → ERROR (all expected failed); still not NOT_FOUND.
        slot = cut_order_window_slot(session, as_of=day, collect_incomplete=True)
        assert slot["collection_status"] in {"PARTIAL", "ERROR"}
        assert slot["evidence_status"] != "NOT_FOUND"
        assert slot["status"] != "NOT_FOUND"
        assert "collection_run" in slot
        assert "不得" in slot["display"] or "ERROR" in slot["display"] or "PARTIAL" in slot["display"]
    reset_engine_cache()


def test_orders_1p6t_amount_only_when_disclosed(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 11)
    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        session.add(
            EventRow(
                event_id="EVT-16t-1",
                title="中际旭创 1.6T 客户验证进展",
                summary="进入客户验证阶段，未披露订单金额",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E2",
                event_status="REPORTED",
                event_type="CUSTOMER_VALIDATION",
                primary_topic="OPTICAL_MODULE",
                topics_json='["optical"]',
                first_seen_at=now,
                last_updated_at=now,
                cluster_key="body:16t",
            )
        )
        session.add(
            EventRow(
                event_id="EVT-16t-2",
                title="某厂商获得 1.6T 订单",
                summary="订单金额约 2 亿美元，分批发货",
                event_date=now,
                evidence_level="A",
                created_at=now,
                evidence_grade="E1",
                event_status="CONFIRMED",
                event_type="ORDER",
                primary_topic="OPTICAL_MODULE",
                topics_json='["optical"]',
                first_seen_at=now,
                last_updated_at=now,
                cluster_key="body:16t2",
            )
        )
        slot = orders_1p6t_slot(session, as_of=day)
        assert slot["has_new_evidence"] is True
        assert slot["counts"]["confirmed"] >= 1
        amounts = [i["order_amount"] for i in slot["items"]]
        assert None in amounts  # undisclosed stays null
        assert any(a is not None for a in amounts)
    reset_engine_cache()


def test_compute_optical_from_docs_preserves_raw(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 11)
    now = datetime(2026, 12, 11, 8, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        session.add(
            RawDocumentRow(
                title="MSFT SEC 10-Q",
                summary='{"ticker":"MSFT"}',
                content="capital expenditures were $12.5 billion in Q1 2025.",
                url="https://www.sec.gov/Archives/edgar/data/test.htm",
                publisher="SEC",
                published_at=now,
                fetched_at=now,
                source_id="sec_edgar",
                source_tier="A",
                source_category="official_filing",
                document_type="announcement",
                content_hash="rawkeep001",
                url_hash="rawkeep001",
                raw_metadata_json='{"ticker":"MSFT","form":"10-Q"}',
                is_mock=False,
            )
        )
        session.add(
            RawDocumentRow(
                title="800G market note",
                summary="800G ASP of $420 mentioned in press",
                content="Analysts cite 800G ASP of $420 for modules.",
                url="https://example.test/800g",
                publisher="Press",
                published_at=now,
                fetched_at=now,
                source_id="rss_news",
                source_tier="C",
                source_category="professional_media",
                document_type="news",
                content_hash="rawkeep002",
                url_hash="rawkeep002",
                raw_metadata_json="{}",
                is_mock=False,
            )
        )
        stats = compute_industry_hard(session, day, lookback_days=30)
        assert stats["optical_quotes_parsed"] >= 1 or stats["capex_written"] >= 1
        raw = session.scalar(
            select(RawDocumentRow).where(RawDocumentRow.content_hash == "rawkeep001")
        )
        assert raw is not None
        assert "capital expenditures" in (raw.content or "")
        industry = industry_section(session, [], as_of=day)
        assert isinstance(industry["光模块"]["800G最新报价变动"], dict)
        assert isinstance(industry["光模块"]["砍单/延期传闻（有/无）"], dict)
        assert industry["光模块"]["砍单/延期传闻（有/无）"]["status"] != "NOT_FOUND"
    reset_engine_cache()


def test_content_hash_dedupe_quotes(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    q = ParsedQuote(
        product_spec="800G",
        channel="asp_press",
        volume_bucket="unknown",
        price=400,
        currency="USD",
        unit="USD/module",
        quote_date=date(2026, 12, 1),
        quote_quality="press",
        source_id="press",
        document_id="same",
        source_url=None,
        notes="",
    )
    with get_session(settings) as session:
        n1 = upsert_optical_prices(session, [q], methodology_version="1.0")
        n2 = upsert_optical_prices(session, [q], methodology_version="1.0")
        assert n1 == 1
        assert n2 == 1  # update same unique key
        assert session.scalars(select(OpticalPriceObservationRow)).all().__len__() == 1
    reset_engine_cache()
