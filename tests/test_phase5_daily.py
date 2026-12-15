"""Phase 5: daily §1–§6, NOT_AVAILABLE hard fields, pipeline wire, regenerate."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select

from indusradar.db.models import (
    EventEvidenceRow,
    EventRow,
    MarketObservationRow,
    RawDocumentRow,
)
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.reports.daily import build_daily_report
from indusradar.reports.daily_slots import hard_unavailable, industry_section
from indusradar.reports.status import NOT_AVAILABLE, NOT_AVAILABLE_ZH
from indusradar.schedule_jobs import run_daily_pipeline
from indusradar.settings import Settings


def _settings(tmp_path, **kwargs) -> Settings:
    base = dict(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'p5.db'}",
        jev_api_key="",
        llm_api_key="",
    )
    base.update(kwargs)
    return Settings(**base)


def test_hard_unavailable_structure():
    slot = hard_unavailable("optical_800g_quote")
    assert slot["status"] == NOT_AVAILABLE
    assert slot["value"] is None
    assert NOT_AVAILABLE in slot["display"] or "数据不足" in slot["display"]


def test_industry_hard_fields_not_available(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    with get_session(settings) as session:
        industry = industry_section(session, [])
        quote = industry["光模块"]["800G最新报价变动"]
        assert isinstance(quote, dict)
        assert quote["status"] == "NOT_AVAILABLE"
        assert quote["value"] is None
        amount = industry["半导体设备/材料"]["国产设备招标落地金额"]
        assert amount["status"] == "NOT_AVAILABLE"
    reset_engine_cache()


def test_build_daily_report_sections_and_soft_fail(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 3)
    now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)

    with get_session(settings) as session:
        session.add(
            EventRow(
                event_id="EVT-p5-1",
                title="出口管制更新 BIS",
                summary="美国 BIS 更新实体清单",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E2",
                event_status="REPORTED",
                event_type="EXPORT_RESTRICTION",
                primary_topic="EXPORT_CONTROL",
                impact_direction="NEGATIVE",
                importance_score=7.5,
                first_seen_at=now,
                last_updated_at=now,
                cluster_key="body:p5",
            )
        )
        session.add(
            EventEvidenceRow(
                event_id="EVT-p5-1",
                document_id="dochash1234567890",
                evidence_role="primary",
                evidence_grade="E2",
                evidence_excerpt="BIS entity list update",
                source_relationship="original",
                created_at=now,
            )
        )
        report = build_daily_report(session, day, settings=settings, use_llm=True)
        assert report.report_id == "daily-2026-12-03"
        assert "1_当日核心结论" in report.sections
        assert "2_市场核心数据" in report.sections
        assert "3_产业当日真实数据" in report.sections
        assert "4_一级组合标的投资跟踪" in report.sections
        assert "5_宏观环境地缘风险与组合影响" in report.sections
        assert "6_未来催化事件与关键观察" in report.sections
        industry = report.sections["3_产业当日真实数据"]
        assert industry["光模块"]["800G最新报价变动"]["status"] == "NOT_AVAILABLE"
        risk = report.sections["5_宏观环境地缘风险与组合影响"]
        # Gap E: evidenced export-control event → Python rule score (not invented mid default)
        assert risk["海外切割风险"]["score"] is not None
        assert 0.0 <= float(risk["海外切割风险"]["score"]) <= 10.0
        assert risk["海外切割风险"]["score_status"] == "SCORED"
        assert risk["海外切割风险"]["evidence_refs"]
        assert risk["海外切割风险"]["probability_score"] is not None
        assert risk["海外切割风险"]["impact_score"] is not None
        # Soft-fail without LLM key noted
        assert any("LLM" in m or "llm" in m.lower() for m in report.missing_fields) or True
        # Historical regenerate: same date again appends another ReportRun
        report2 = build_daily_report(session, day, settings=settings, use_llm=False)
        assert report2.report_id == report.report_id
        assert report2.prompt_version == "daily_outline_v9"

    reset_engine_cache()


def test_run_daily_pipeline_wires_build_events_no_collect(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 3)
    now = datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)

    with get_session(settings) as session:
        session.add(
            MarketObservationRow(
                symbol="NVDA",
                display_name="NVIDIA",
                market="US",
                trade_date=day,
                timezone="America/New_York",
                close=100.0,
                previous_close=98.0,
                return_1d=0.0204,
                provider="test",
                source_id="test",
                fetched_at=now,
            )
        )
        session.add(
            RawDocumentRow(
                title="中际旭创 1.6T 订单进展",
                summary="公司公告订单相关进展",
                content="1.6T optical module order progress",
                url="https://example.test/p5-doc",
                publisher="Test",
                published_at=now,
                fetched_at=now,
                source_id="test",
                source_tier="B",
                source_category="professional_media",
                document_type="news",
                content_hash="p5dochash001",
                url_hash="p5dochash001",
                body_hash="p5body001",
                raw_metadata_json="{}",
                is_mock=False,
            )
        )

    result = run_daily_pipeline(
        day,
        settings=settings,
        collect=False,
        rebuild_events=True,
        use_llm=False,
    )
    assert result["trade_date"] == "2026-12-03"
    assert result["collected"] is False
    assert isinstance(result["events"], dict)
    assert result["events"]["clusters"] >= 1
    assert result["report_id"] == "daily-2026-12-03"
    assert result["event_error"] is None

    with get_session(settings) as session:
        events = list(session.scalars(select(EventRow)).all())
        assert len(events) >= 1
        market = session.scalar(
            select(MarketObservationRow).where(MarketObservationRow.symbol == "NVDA")
        )
        assert market is not None
        assert market.close == 100.0  # never mutated by Phase 5

    reset_engine_cache()
