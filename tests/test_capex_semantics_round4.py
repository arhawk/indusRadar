"""Round-4 CapEx semantic regression — third-round real error cases."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select

from indusradar.db.models import CapexObservationRow, RawDocumentRow, SourceHealthRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.optical_metrics.capex_calc import (
    capex_slot,
    extract_capex_from_text,
    reclassify_existing_capex_rows,
    upsert_capex_rows,
)
from indusradar.optical_metrics.capex_semantics import (
    ACCOUNT_CASH_CAPEX,
    ACCOUNT_DEPRECIATION,
    ACCOUNT_LEASE_ADDITIONS,
    ACCOUNT_PPE_AP,
    INVALID,
    classify_capex_window,
)
from indusradar.optical_metrics.orders_1p6t import orders_1p6t_slot
from indusradar.settings import Settings


def _settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'r4.db'}",
        jev_api_key="",
        llm_api_key="",
    )


def _mark_ok(session, ids: list[str]) -> None:
    now = datetime.now(timezone.utc)
    for sid in ids:
        session.add(
            SourceHealthRow(
                source_id=sid, ok=True, item_count=1, checked_at=now
            )
        )


def test_msft_ppe_ap_not_cash_capex():
    text = (
        "Depreciation expense was $ 11.1 billion and $ 7.1 billion for the three months "
        "ended September 30, 2026 and 2025, respectively. As of September 30, 2026 and "
        "June 30, 2026, purchases of property and equipment remaining in accounts payable "
        "were $ 26.5 billion and $ 26.7 billion, respectively."
    )
    rows, _ = extract_capex_from_text(
        text, ticker="MSFT", source_id="sec_edgar", document_id="msft_ap"
    )
    # Must not treat 26.5 as CASH_CAPEX
    cash = [r for r in rows if r.account_type == ACCOUNT_CASH_CAPEX]
    assert cash == []
    ap = [r for r in rows if r.account_type == ACCOUNT_PPE_AP]
    assert ap
    assert any(abs((r.value or 0) - 26.5) < 1e-6 for r in ap)
    assert all(r.verification_status == INVALID for r in ap)


def test_msft_depreciation_not_capex_prior():
    text = (
        "Depreciation expense was $ 11.1 billion and $ 7.1 billion for the three months "
        "ended September 30, 2026 and 2025, respectively. As of September 30, 2026 and "
        "June 30, 2026, purchases of property and equipment remaining in accounts payable "
        "were $ 26.5 billion and $ 26.7 billion, respectively."
    )
    rows, _ = extract_capex_from_text(
        text, ticker="MSFT", source_id="sec_edgar", document_id="msft_dep",
        period_fallback="FY2026",
    )
    # 7.1 must not become cash CapEx prior for YoY against 26.5
    for r in rows:
        if abs((r.value or 0) - 7.1) < 1e-6:
            assert r.account_type == ACCOUNT_DEPRECIATION
        if abs((r.value or 0) - 26.5) < 1e-6:
            assert r.account_type == ACCOUNT_PPE_AP
    # No pair should claim CHANGED YoY across these types
    assert not any(r.change_status == "CHANGED" for r in rows)


def test_msft_265_vs_71_no_yoy(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    text = (
        "Depreciation expense was $ 11.1 billion and $ 7.1 billion for the three months "
        "ended September 30, 2026 and 2025, respectively. As of September 30, 2026 and "
        "June 30, 2026, purchases of property and equipment remaining in accounts payable "
        "were $ 26.5 billion and $ 26.7 billion, respectively."
    )
    rows, _ = extract_capex_from_text(
        text, ticker="MSFT", source_id="sec_edgar", document_id="msft_yoy",
        period_fallback="FY2026",
    )
    with get_session(settings) as session:
        _mark_ok(session, ["sec_edgar", "company_ir"])
        upsert_capex_rows(session, rows, methodology_version="1.2")
        stored = list(session.scalars(select(CapexObservationRow)).all())
        for r in stored:
            assert r.yoy_change is None or r.change_status == "INVALID_COMPARISON"
            assert r.change_status != "CHANGED"
        slot = capex_slot(session, as_of="2026-12-14")
        # Formal zone empty (not VERIFIED cash)
        assert slot["items"] == []
        assert slot["anomaly_review"]
        assert slot["change_status"] == "UNDETERMINED"
        assert "YoY" not in (slot["display"] or "") or "+273" not in (slot["display"] or "")
    reset_engine_cache()


def test_meta_ppe_ap_not_cash():
    text = (
        "Non-cash investing and financing activities: Property and equipment in accounts "
        "payable and accrued expenses and other current liabilities $ 21,109 "
        "(in millions) $ 9,136"
    )
    # Ensure header scale path + AP classification
    text2 = (
        "Supplemental disclosures (in millions) "
        "Property and equipment in accounts payable and accrued expenses "
        "and other current liabilities $21,109"
    )
    rows, _ = extract_capex_from_text(
        text2, ticker="META", source_id="sec_edgar", document_id="meta_ap"
    )
    assert rows
    assert all(r.account_type == ACCOUNT_PPE_AP for r in rows)
    assert all(r.verification_status == INVALID for r in rows)
    assert not any(r.account_type == ACCOUNT_CASH_CAPEX for r in rows)


def test_amzn_finance_lease_not_cash():
    text = (
        "Property and equipment acquired under finance leases was $977 million and "
        "$1.5 billion during Q3 2025 and Q3 2026."
    )
    rows, _ = extract_capex_from_text(
        text, ticker="AMZN", source_id="sec_edgar", document_id="amzn_lease"
    )
    assert rows
    assert all(r.account_type == ACCOUNT_LEASE_ADDITIONS for r in rows)
    assert all(r.verification_status == INVALID for r in rows)


def test_cash_capex_classified_but_unverified():
    text = (
        "Cash capital expenditures were $34.2 billion and $75.9 billion during "
        "Q3 2025 and Q3 2026."
    )
    rows, _ = extract_capex_from_text(
        text, ticker="AMZN", source_id="sec_edgar", document_id="amzn_cash",
        period_fallback="2026Q3",
    )
    cash = [r for r in rows if r.account_type == ACCOUNT_CASH_CAPEX]
    assert cash
    assert all(r.verification_status == "UNVERIFIED" for r in cash)


def test_orders_doc_hit_not_order_evidence(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 14)
    now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        _mark_ok(session, ["rss_news", "cninfo_filings", "company_ir", "sec_edgar"])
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
                content_hash="r4doc1",
                url_hash="r4doc1",
                raw_metadata_json="{}",
                is_mock=False,
            )
        )
        slot = orders_1p6t_slot(session, as_of=day)
        assert slot["collection_status"] == "COMPLETE"
        assert slot["evidence_status"] != "AVAILABLE"
        assert slot.get("has_structured_evidence") is False
        assert slot.get("has_document_context") is True
        # Must not claim order evidence via status/display
        assert slot["data_status"] == "NOT_AVAILABLE"
        assert "订单证据" not in (slot["display"] or "") or "≠" in (slot["display"] or "")
        assert "结构化事件" in (slot["display"] or "") or "文档层" in (slot["display"] or "")
    reset_engine_cache()


def test_complete_without_evidence_statuses(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 14)
    with get_session(settings) as session:
        _mark_ok(session, ["rss_news", "cninfo_filings", "company_ir", "sec_edgar"])
        slot = orders_1p6t_slot(session, as_of=day)
        assert slot["collection_status"] == "COMPLETE"
        assert slot["evidence_status"] == "NOT_FOUND"
        assert slot["data_status"] == "NOT_AVAILABLE"
    reset_engine_cache()


def test_reclassify_preserves_excerpt(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    with get_session(settings) as session:
        _mark_ok(session, ["sec_edgar", "company_ir"])
        session.add(
            CapexObservationRow(
                metric_id="old1",
                ticker="MSFT",
                period="FY2026",
                metric_kind="total_capex",
                value=26.5,
                unit="USD_billions",
                currency="USD",
                yoy_change=273.2,
                source_id="sec_edgar",
                source_ids_json='["sec_edgar"]',
                document_id="doc1",
                source_url="https://sec.example/msft",
                methodology_version="1.1",
                data_status="available",
                excerpt="purchases of property and equipment remaining in accounts payable were $ 26.5 billion",
                source_excerpt="purchases of property and equipment remaining in accounts payable were $ 26.5 billion",
                reported_value=26.5,
                reported_unit="USD_billion",
                change_status="CHANGED",
                fetched_at=datetime.now(timezone.utc),
                is_mock=False,
            )
        )
        session.flush()
        n = reclassify_existing_capex_rows(session)
        assert n >= 1
        row = session.scalar(select(CapexObservationRow).where(CapexObservationRow.ticker == "MSFT"))
        assert row is not None
        assert "accounts payable" in (row.source_excerpt or "")
        assert row.account_type == ACCOUNT_PPE_AP
        assert row.verification_status == INVALID
        assert row.yoy_change is None
        assert row.change_status == "INVALID_COMPARISON"
    reset_engine_cache()


def test_classify_helpers_direct():
    assert classify_capex_window(
        "purchases of property and equipment remaining in accounts payable were $26.5 billion"
    ).account_type == ACCOUNT_PPE_AP
    assert classify_capex_window(
        "Depreciation expense was $7.1 billion"
    ).account_type == ACCOUNT_DEPRECIATION
    assert classify_capex_window(
        "Property and equipment acquired under finance leases was $977 million"
    ).account_type == ACCOUNT_LEASE_ADDITIONS
