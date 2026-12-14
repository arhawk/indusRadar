"""Round-2 optical data quality: statuses, units, missing≠zero, today+history."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select

from indusradar.db.models import CapexObservationRow, CollectionQualityRunRow, SourceHealthRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.optical_metrics.capex_calc import capex_slot, extract_capex_from_text, upsert_capex_rows
from indusradar.optical_metrics.cut_order_windows import cut_order_window_slot
from indusradar.optical_metrics.orders_1p6t import orders_1p6t_slot
from indusradar.optical_metrics.pipeline import compute_optical_metrics
from indusradar.db.models import RawDocumentRow
from indusradar.settings import Settings


def _settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'q2.db'}",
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
                item_count=1 if ok else 0,
                error=None if ok else "fail",
                checked_at=now,
            )
        )


def test_missing_not_zero_and_quote_quality_counters(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 14)
    now = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        _mark_sources_ok(session, ["optical_quote", "rss_news"], ok=True)
        session.add(
            RawDocumentRow(
                title="TrendForce press listing",
                summary="optical module news without ASP",
                content="800G demand remains strong but no price disclosed.",
                url="https://example.test/tf",
                publisher="tf",
                published_at=now,
                fetched_at=now,
                source_id="optical_quote",
                source_tier="C",
                document_type="news",
                content_hash="q2page1",
                url_hash="q2page1",
                raw_metadata_json="{}",
                is_mock=False,
            )
        )
        stats = compute_optical_metrics(session, day)
        assert stats["pages_scanned"] >= 1
        assert stats["valid_quote_count"] == 0
        assert stats["numeric_quote_count"] == 0
        q = stats["quote_quality"]
        assert q["data_status"] == "NOT_AVAILABLE"
        assert q["missing_reason"]
        assert "0" not in (q["missing_reason"] or "") or "valid_quote_count=0" in q["missing_reason"]
        # Explicit: absence is not a zero price
        assert q.get("extras", {}).get("valid_quote_count") == 0
    reset_engine_cache()


def test_no_search_hit_not_event_absence_unless_complete(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 14)
    with get_session(settings) as session:
        # Incomplete sources → PARTIAL, not NOT_FOUND
        _mark_sources_ok(session, ["rss_news"], ok=True)
        _mark_sources_ok(session, ["cninfo_filings"], ok=False)
        slot = orders_1p6t_slot(session, as_of=day)
        assert slot["status"] == "PARTIAL"
        assert slot["status"] != "NOT_FOUND"
        assert "search" in slot

        # All expected OK + no hits → NOT_FOUND allowed
        for r in list(session.scalars(select(SourceHealthRow)).all()):
            session.delete(r)
        session.flush()
        _mark_sources_ok(
            session,
            ["rss_news", "cninfo_filings", "company_ir", "sec_edgar"],
            ok=True,
        )
        session.flush()
        slot2 = orders_1p6t_slot(session, as_of=day)
        assert slot2["collection_status"] == "COMPLETE"
        assert slot2["evidence_status"] == "NOT_FOUND"
        assert slot2["data_status"] == "NOT_AVAILABLE"
    reset_engine_cache()


def test_capex_rejects_unlabeled_scale_and_undetermined_change(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    # Unlabeled $6.7 must be rejected (would have become false "6.7bn")
    accepted, rejected = extract_capex_from_text(
        "capital expenditures were $6.7 in the period.",
        ticker="MSFT",
        source_id="sec_edgar",
        document_id="bad",
    )
    assert accepted == []
    assert rejected >= 1

    ok, _ = extract_capex_from_text(
        "For fiscal year 2025, cash capital expenditures were $34.91 billion.",
        ticker="META",
        source_id="sec_edgar",
        document_id="meta1",
        period_fallback="FY2025",
    )
    assert ok
    assert ok[0].reported_unit == "USD_billion"
    assert ok[0].value == 34.91
    assert ok[0].account_type == "CASH_CAPEX"

    with get_session(settings) as session:
        _mark_sources_ok(session, ["sec_edgar", "company_ir"], ok=True)
        upsert_capex_rows(session, ok, methodology_version="1.2")
        slot = capex_slot(session, as_of="2026-12-14")
        assert slot["change_status"] == "UNDETERMINED"
        assert "changed" not in slot or slot.get("changed") is not False
        # UNVERIFIED cash → pending zone, not formal VERIFIED items
        pool = slot["items"] or slot["pending_verification"]
        assert pool
        assert pool[0]["change_status"] == "UNDETERMINED"
        assert pool[0]["source_document_id"]
        assert pool[0]["unit"] == "USD_billions"
    reset_engine_cache()


def test_cut_not_found_only_when_complete(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 11)
    hist = date(2026, 12, 1)
    with get_session(settings) as session:
        _mark_sources_ok(
            session,
            ["rss_news", "cninfo_filings", "sec_edgar", "company_ir", "official_policy"],
            ok=True,
        )
        today = cut_order_window_slot(session, as_of=day)
        assert today["collection_status"] == "COMPLETE"
        assert today["evidence_status"] == "NOT_FOUND"
        assert today["data_status"] == "NOT_AVAILABLE"

        hist_slot = cut_order_window_slot(session, as_of=hist)
        assert hist_slot["evidence_status"] == "NOT_FOUND"

        # One failure → PARTIAL collection, never evidence NOT_FOUND
        for r in list(session.scalars(select(SourceHealthRow)).all()):
            if r.source_id == "rss_news":
                r.ok = False
        partial = cut_order_window_slot(session, as_of=day)
        assert partial["collection_status"] == "PARTIAL"
        assert partial["evidence_status"] != "NOT_FOUND"
        assert partial["status"] == "PARTIAL"

        runs = list(session.scalars(select(CollectionQualityRunRow)).all())
        assert any(r.pipeline == "cut_order" for r in runs)
    reset_engine_cache()
