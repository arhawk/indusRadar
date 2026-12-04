"""Gap A: industry hard-data — CNY parse, tender aggregate, NOT_AVAILABLE plumbing."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select

from indusradar.db.models import IndustryHardObservationRow, RawDocumentRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.industry_hard import (
    FIELD_HBM3E,
    FIELD_OPTICAL_800G,
    FIELD_TENDER_AMOUNT,
    FIELD_UTILIZATION,
    compute_industry_hard,
    hard_field_slot,
    parse_cny_amount,
    tender_amount_slot,
)
from indusradar.reports.daily_slots import industry_section
from indusradar.settings import Settings


def _settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'hard.db'}",
        jev_api_key="",
        llm_api_key="",
    )


def test_parse_cny_award_prefers_total_award():
    text = (
        "总中标金额 ￥445.300000 万元（人民币） "
        "中标（成交）金额：445.3000000（万元） "
        "预算金额 500.00 万元"
    )
    parsed = parse_cny_amount(text)
    assert parsed is not None
    assert parsed["amount_type"] == "award"
    assert parsed["label"] == "总中标金额"
    assert abs(parsed["amount_cny"] - 445.3 * 10_000) < 1e-6


def test_parse_cny_ignores_unlabeled_noise():
    assert parse_cny_amount("半导体设备采购项目公告 2026年12月") is None


def test_compute_industry_hard_tender_and_status(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 3)
    now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        session.add(
            RawDocumentRow(
                title="[政府采购] 某研究所半导体设备采购项目中标公告",
                summary="keyword=半导体; 总中标金额=1396.6万元",
                content="总中标金额 ￥1396.600000 万元（人民币） 中标（成交）金额：1396.6000000（万元）",
                url="https://www.ccgp.gov.cn/example/award.htm",
                publisher="中国政府采购网",
                published_at=now,
                fetched_at=now,
                language="zh",
                source_id="ccgp_tenders",
                source_name="中国政府采购网",
                source_tier="B",
                source_category="tender",
                document_type="tender",
                content_hash="hash_award_001",
                url_hash="url_award_001",
                raw_metadata_json=(
                    '{"keyword":"半导体","amount_cny":13966000.0,'
                    '"amount_type":"award","label":"总中标金额","unit_raw":"万元"}'
                ),
                is_mock=False,
            )
        )
        stats = compute_industry_hard(session, day, lookback_days=14)
        assert stats["tender_observations"] >= 1

        rows = list(
            session.scalars(
                select(IndustryHardObservationRow).where(
                    IndustryHardObservationRow.field_id == FIELD_TENDER_AMOUNT,
                    IndustryHardObservationRow.data_status == "available",
                )
            ).all()
        )
        assert len(rows) == 1
        assert rows[0].value == 13966000.0
        assert rows[0].evidence_grade == "E1"

        for field in (FIELD_OPTICAL_800G, FIELD_HBM3E, FIELD_UTILIZATION):
            status = session.scalar(
                select(IndustryHardObservationRow).where(
                    IndustryHardObservationRow.field_id == field,
                    IndustryHardObservationRow.data_status == "NOT_AVAILABLE",
                )
            )
            assert status is not None
            assert status.value is None

        slot = tender_amount_slot(session, start=day, end=day)
        assert slot["status"] == "available"
        assert slot["value"] == 13966000.0
        assert slot["count"] == 1
        assert "万元" in slot["display"]

        industry = industry_section(session, [], as_of=day)
        assert industry["半导体设备/材料"]["国产设备招标落地金额"]["status"] == "available"
        assert industry["光模块"]["800G最新报价变动"]["status"] == "NOT_AVAILABLE"
        assert industry["HBM/存储"]["HBM3E现货价格波动"]["status"] == "NOT_AVAILABLE"
        assert industry["HBM/存储"]["封测稼动率"]["status"] == "NOT_AVAILABLE"
        assert "attempted_sources" in industry["光模块"]["800G最新报价变动"]

        na = hard_field_slot(session, FIELD_OPTICAL_800G, as_of=day)
        assert na["status"] == "NOT_AVAILABLE"
        assert na["value"] is None
    reset_engine_cache()
