"""Evidence-chain round-5: quote terms, 1.6T outlook, CapEx guidance history, cut verify."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from indusradar.db.models import (
    CapexObservationRow,
    DocumentLinkRow,
    EventEvidenceRow,
    EventRow,
    OpticalPriceObservationRow,
    RawDocumentRow,
    SourceHealthRow,
)
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.industry_hard import FIELD_OPTICAL_800G, hard_field_slot
from indusradar.optical_metrics.capex_calc import ParsedCapex, capex_slot, upsert_capex_rows
from indusradar.optical_metrics.cut_order_windows import (
    VERIFY_CONFLICT,
    VERIFY_SINGLE,
    cut_order_window_slot,
)
from indusradar.optical_metrics.orders_1p6t import classify_order_stage, orders_1p6t_slot
from indusradar.optical_metrics.quote_calc import ParsedQuote, upsert_optical_prices
from indusradar.settings import Settings


def _settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'ev5.db'}",
        jev_api_key="",
        llm_api_key="",
    )


def _health_ok(session, source_ids: list[str]) -> None:
    now = datetime.now(timezone.utc)
    for sid in source_ids:
        session.add(
            SourceHealthRow(
                source_id=sid,
                ok=True,
                item_count=1,
                checked_at=now,
            )
        )


def test_quote_different_trade_terms_no_change(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    with get_session(settings) as session:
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
            source_url=None,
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
            source_url=None,
            notes="",
            quote_type="asp_press",
            region="US",
            trade_terms="CIF",  # different Incoterm → not comparable
        )
        upsert_optical_prices(session, [q1, q2], methodology_version="1.3")
        latest = max(
            session.scalars(select(OpticalPriceObservationRow)).all(),
            key=lambda r: r.quote_date,
        )
        assert latest.price_change_pct is None
        assert latest.previous_price is None
        slot = hard_field_slot(session, FIELD_OPTICAL_800G, as_of=date(2026, 12, 1))
        assert slot["change_status"] == "UNDETERMINED"
        assert slot["price_change_pct"] is None
    reset_engine_cache()


def test_quote_unknown_terms_no_change(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    with get_session(settings) as session:
        q1 = ParsedQuote(
            product_spec="800G",
            channel="asp_press",
            volume_bucket="unknown",
            price=500,
            currency="USD",
            unit="USD/module",
            quote_date=date(2026, 11, 1),
            quote_quality="press",
            source_id="press",
            document_id="d1",
            source_url=None,
            notes="",
        )
        q2 = ParsedQuote(
            product_spec="800G",
            channel="asp_press",
            volume_bucket="unknown",
            price=450,
            currency="USD",
            unit="USD/module",
            quote_date=date(2026, 12, 1),
            quote_quality="press",
            source_id="press",
            document_id="d2",
            source_url=None,
            notes="",
        )
        upsert_optical_prices(session, [q1, q2], methodology_version="1.3")
        latest = max(
            session.scalars(select(OpticalPriceObservationRow)).all(),
            key=lambda r: r.quote_date,
        )
        assert latest.price_change_pct is None
    reset_engine_cache()


def test_orders_outlook_not_confirmed(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    assert classify_order_stage("公司预计明年 1.6T 出货放量") == "MANAGEMENT_OUTLOOK"
    assert classify_order_stage("中际旭创获得 1.6T 订单") == "ORDER"
    as_of = date(2026, 12, 10)
    now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        _health_ok(session, ["rss_news", "cninfo_filings", "company_ir", "sec_edgar"])
        session.add(
            EventRow(
                event_id="e_outlook",
                title="厂商预计 1.6T 明年上量",
                summary="管理层展望 guidance：有望在明年实现 1.6T 出货",
                event_date=now,
                topics_json='["OPTICAL_MODULE"]',
                entities_json="[]",
                evidence_level="E1",
                evidence_json="[]",
                open_questions_json="[]",
                created_at=now,
                first_seen_at=now,
                last_updated_at=now,
                event_type="MANAGEMENT_GUIDANCE",
                primary_topic="OPTICAL_MODULE",
                event_status="CONFIRMED",
                evidence_grade="E1",
                jev_summary_json="{}",
            )
        )
        session.add(
            EventRow(
                event_id="e_order",
                title="中际旭创签署 1.6T 订单",
                summary="公司公告获得 1.6T optical module 订单",
                event_date=now,
                topics_json='["OPTICAL_MODULE"]',
                entities_json="[]",
                evidence_level="E2",
                evidence_json="[]",
                open_questions_json="[]",
                created_at=now,
                first_seen_at=now,
                last_updated_at=now,
                event_type="ORDER",
                primary_topic="OPTICAL_MODULE",
                event_status="REPORTED",
                evidence_grade="E2",
                jev_summary_json="{}",
            )
        )
        session.add(
            RawDocumentRow(
                title="投资者关系活动记录表：交流 1.6T 进展",
                summary="投资者交流纪要",
                content="讨论 1.6T sampling",
                url="https://example.test/ir",
                publisher="cninfo",
                published_at=now,
                fetched_at=now,
                source_id="cninfo",
                content_hash="irhash1",
                document_type="announcement",
            )
        )
        slot = orders_1p6t_slot(session, as_of=as_of)
        assert slot["counts"]["outlook"] >= 1
        assert all(i["event_id"] != "e_outlook" for i in slot["items"])
        assert any(i["event_id"] == "e_order" for i in slot["items"])
        assert all(i.get("stage") for i in slot["items"] + slot["outlook_items"])
        assert slot["search"]["ir_doc_hits_n"] >= 1
        assert "付费" in slot["search"]["coverage_note"]
    reset_engine_cache()


def test_capex_guidance_history_multi_doc(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    with get_session(settings) as session:
        _health_ok(session, ["sec_edgar", "company_ir"])
        rows = [
            ParsedCapex(
                ticker="MSFT",
                company="Microsoft",
                period="GUIDANCE_2026",
                period_type="guidance",
                fiscal_period="GUIDANCE_2026",
                metric_kind="guidance_total",
                value=50.0,
                unit="USD_billions",
                currency="USD",
                reported_value=50.0,
                reported_unit="USD_billion",
                capex_definition="cash capital expenditures (PPE)",
                includes_finance_leases="unknown",
                management_guidance="expect CapEx ~$50 billion",
                source_id="sec_edgar",
                document_id="doc_a",
                source_url="https://example.test/a",
                evidence_grade="E1",
                excerpt="expect CapEx ~$50 billion",
                source_excerpt="expect CapEx ~$50 billion",
                extraction_method="test",
                data_status="available",
                account_type="CAPEX_GUIDANCE",
                verification_status="UNVERIFIED",
                evidence_status="AVAILABLE",
                guidance_as_of=date(2026, 1, 15),
            ),
            ParsedCapex(
                ticker="MSFT",
                company="Microsoft",
                period="GUIDANCE_2026",
                period_type="guidance",
                fiscal_period="GUIDANCE_2026",
                metric_kind="guidance_total",
                value=55.0,
                unit="USD_billions",
                currency="USD",
                reported_value=55.0,
                reported_unit="USD_billion",
                capex_definition="cash capital expenditures (PPE)",
                includes_finance_leases="unknown",
                management_guidance="raised CapEx guidance to $55 billion",
                source_id="sec_edgar",
                document_id="doc_b",
                source_url="https://example.test/b",
                evidence_grade="E1",
                excerpt="raised CapEx guidance to $55 billion",
                source_excerpt="raised CapEx guidance to $55 billion",
                extraction_method="test",
                data_status="available",
                account_type="CAPEX_GUIDANCE",
                verification_status="UNVERIFIED",
                evidence_status="AVAILABLE",
                guidance_as_of=date(2026, 6, 1),
            ),
            ParsedCapex(
                ticker="MSFT",
                company="Microsoft",
                period="2025Q4",
                period_type="quarter",
                fiscal_period="2025Q4",
                metric_kind="lease_additions",
                value=3.0,
                unit="USD_billions",
                currency="USD",
                reported_value=3.0,
                reported_unit="USD_billion",
                capex_definition="PPE acquired under finance leases",
                includes_finance_leases="yes",
                management_guidance=None,
                source_id="sec_edgar",
                document_id="doc_lease",
                source_url="https://example.test/l",
                evidence_grade="E1",
                excerpt="PPE acquired under finance leases was $3.0 billion",
                source_excerpt="PPE acquired under finance leases was $3.0 billion",
                extraction_method="test",
                data_status="available",
                account_type="LEASE_ADDITIONS",
                verification_status="INVALID",
                evidence_status="CONFLICTED",
            ),
        ]
        upsert_capex_rows(session, rows, methodology_version="1.3")
        stored = list(session.scalars(select(CapexObservationRow)).all())
        assert len([r for r in stored if r.account_type == "CAPEX_GUIDANCE"]) == 2
        slot = capex_slot(session, as_of="2026-12-10")
        assert len(slot["guidance_history"]) >= 2
        assert slot["guidance_history"][0]["guidance_as_of"] >= slot["guidance_history"][1]["guidance_as_of"]
        assert slot["lease_and_aux"]
        assert all(it.get("yoy_pct") is None for it in slot["lease_and_aux"])
    reset_engine_cache()


def test_cut_reprint_single_source_and_conflict(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    as_of = date(2026, 12, 10)
    now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        _health_ok(
            session,
            ["rss_news", "cninfo_filings", "sec_edgar", "company_ir", "official_policy"],
        )
        session.add(
            RawDocumentRow(
                title="某厂商砍单传闻",
                summary="砍单",
                content="砍单 delay",
                url="https://example.test/orig",
                publisher="AlphaWire",
                published_at=now,
                fetched_at=now,
                source_id="rss_news",
                source_tier="C",
                content_hash="orig1",
                body_hash="body1",
            )
        )
        session.add(
            RawDocumentRow(
                title="转载：某厂商砍单传闻",
                summary="砍单",
                content="砍单 delay",
                url="https://example.test/reprint",
                publisher="BetaWire",
                published_at=now,
                fetched_at=now,
                source_id="rss_news",
                source_tier="C",
                content_hash="rep1",
                body_hash="body1",
                reprint_of_hash="orig1",
            )
        )
        session.add(
            DocumentLinkRow(
                from_content_hash="rep1",
                to_content_hash="orig1",
                relation="reprint_of",
                created_at=now,
            )
        )
        session.add(
            EventRow(
                event_id="cut1",
                title="某厂商砍单传闻",
                summary="供应链传出砍单",
                event_date=now,
                topics_json='["OPTICAL_MODULE"]',
                entities_json="[]",
                evidence_level="E3",
                evidence_json="[]",
                open_questions_json="[]",
                created_at=now,
                first_seen_at=now,
                last_updated_at=now,
                event_type="CUT_ORDER",
                event_status="REPORTED",
                evidence_grade="E3",
                cluster_key="cluster_cut_a",
                jev_summary_json="{}",
            )
        )
        session.add(
            EventEvidenceRow(
                event_id="cut1",
                document_id="orig1",
                evidence_role="primary",
                source_relationship="original",
                created_at=now,
            )
        )
        session.add(
            EventEvidenceRow(
                event_id="cut1",
                document_id="rep1",
                evidence_role="reprint",
                source_relationship="reprint",
                created_at=now,
            )
        )
        slot = cut_order_window_slot(session, as_of=as_of, collect_incomplete=False)
        assert slot["has_new_evidence"] is True
        w30 = slot["windows"]["30d"]
        assert w30["independent_source_n"] == 1
        assert w30["verification_status"] == VERIFY_SINGLE

        # Conflict event
        session.add(
            EventRow(
                event_id="cut2",
                title="另一条延期冲突报道",
                summary="延期 push out — 有人否认砍单",
                event_date=now,
                topics_json='["OPTICAL_MODULE"]',
                entities_json="[]",
                evidence_level="E2",
                evidence_json="[]",
                open_questions_json="[]",
                created_at=now,
                first_seen_at=now,
                last_updated_at=now,
                event_type="DELAY",
                event_status="CONFLICTED",
                evidence_grade="E2",
                cluster_key="cluster_cut_b",
                jev_summary_json="{}",
            )
        )
        session.add(
            EventEvidenceRow(
                event_id="cut2",
                document_id="orig1",
                evidence_role="conflicting",
                source_relationship="related",
                created_at=now,
            )
        )
        slot2 = cut_order_window_slot(session, as_of=as_of, collect_incomplete=False)
        assert any(
            c.get("verification_status") == VERIFY_CONFLICT
            for w in slot2["windows"].values()
            for c in w.get("clusters") or []
        )
    reset_engine_cache()


def test_cut_not_found_not_no_risk(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    with get_session(settings) as session:
        _health_ok(
            session,
            ["rss_news", "cninfo_filings", "sec_edgar", "company_ir", "official_policy"],
        )
        slot = cut_order_window_slot(
            session, as_of=date(2026, 12, 10), collect_incomplete=False
        )
        assert slot["evidence_status"] == "NOT_FOUND"
        assert "≠" in slot["display"] or "确认产业无砍单" in slot["display"]
        assert "无砍单风险" in slot["display"] or "≠" in slot["display"]
    reset_engine_cache()
