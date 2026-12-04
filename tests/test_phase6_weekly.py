"""Phase 6: weekly reuse, theses, scenarios as假设, event history, NOT_AVAILABLE."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select

from indusradar.db.models import (
    DailyMetricRow,
    EventRow,
    MarketObservationRow,
    ResearchThesisRow,
    ThesisReviewRow,
)
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.reports.weekly import build_weekly_report, week_id_for, week_range
from indusradar.reports.weekly_slots import ASSUMPTION_TAG, scenario_stress_section
from indusradar.schedule_jobs import run_weekly_pipeline
from indusradar.settings import Settings
from indusradar.theses import review_theses_for_week, seed_theses_from_watchlist


def _settings(tmp_path, **kwargs) -> Settings:
    base = dict(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'p6.db'}",
        jev_api_key="",
        llm_api_key="",
    )
    base.update(kwargs)
    return Settings(**base)


def test_scenario_stress_marked_as_assumption():
    sec = scenario_stress_section()
    assert ASSUMPTION_TAG in sec["disclaimer"]
    for key in ("温和情景（地缘缓和）", "中度情景（分层切割）", "硬切割情景（极端脱钩）"):
        assert sec[key]["portfolio_return"] is None
        assert sec[key]["portfolio_return_status"] == "NOT_AVAILABLE"
        assert ASSUMPTION_TAG in sec[key]["tag"]


def test_seed_and_review_theses(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    with get_session(settings) as session:
        n = seed_theses_from_watchlist(session, settings=settings)
        assert n >= 1
        theses = list(session.scalars(select(ResearchThesisRow)).all())
        assert theses
        assert all(t.status == "ACTIVE" for t in theses)

        now = datetime(2026, 12, 3, tzinfo=timezone.utc)
        session.add(
            EventRow(
                event_id="EVT-p6-geo",
                title="出口管制加码 地缘切割升级",
                summary="BIS 新规强化高端切割",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E2",
                event_status="REPORTED",
                impact_direction="NEGATIVE",
                importance_score=8.0,
                first_seen_at=now,
                last_updated_at=now,
                primary_topic="EXPORT_CONTROL",
            )
        )
        reviews = review_theses_for_week(
            session, "2026-W49", [], settings=settings, use_llm=False
        )
        # empty events → UNCHANGED
        assert reviews
        assert all(r["review_status"] in {
            "CONFIRMED", "WEAKENED", "INVALIDATED", "UNCHANGED", "NEEDS_REVIEW"
        } for r in reviews)
        hist = list(session.scalars(select(ThesisReviewRow)).all())
        assert hist
    reset_engine_cache()


def test_weekly_report_reuse_and_sections(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 3)  # Thursday → ISO week 2026-W49
    wid = week_id_for(day)
    start, end = week_range(wid)
    assert start <= day <= end
    now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)

    with get_session(settings) as session:
        # Two metric days → week move without re-collect
        for d, close in ((date(2026, 12, 1), 100.0), (date(2026, 12, 3), 105.0)):
            session.add(
                DailyMetricRow(
                    symbol="NVDA",
                    market="US",
                    trade_date=d,
                    close=close,
                    previous_close=close - 1,
                    return_1d=0.01,
                    pct_change_1d=1.0,
                    provider="test",
                    data_status="available",
                    computed_at=now,
                )
            )
        session.add(
            MarketObservationRow(
                symbol="NVDA",
                display_name="NVIDIA",
                market="US",
                trade_date=day,
                timezone="America/New_York",
                close=105.0,
                provider="test",
                source_id="test",
                fetched_at=now,
            )
        )
        session.add(
            EventRow(
                event_id="EVT-p6-1",
                title="光模块 1.6T 订单进展",
                summary="订单相关公开信息",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E2",
                event_type="ORDER",
                primary_topic="OPTICAL_MODULE",
                importance_score=7.0,
                first_seen_at=now,
                last_updated_at=now,
                gpt_upgraded=False,
            )
        )

        report = build_weekly_report(session, wid, settings=settings, use_llm=False)
        assert report.prompt_version == "weekly_outline_v6"
        assert "3_细分赛道周度量化数据" in report.sections
        optical = report.sections["3_细分赛道周度量化数据"]["光模块&光芯片"]
        assert optical["800G/1.6T周度报价变化"]["status"] == "NOT_AVAILABLE"
        assert optical["北美客户砍单/延期真实比例"]["status"] == "NOT_AVAILABLE"
        assert optical["砍单/延期事件条数"]["value"] == 0
        assert isinstance(optical["头部厂商长协落地情况"], dict)
        assert "event_count" in optical["头部厂商长协落地情况"]
        scenarios = report.sections["6_三大情景压力测试"]
        assert ASSUMPTION_TAG in scenarios["disclaimer"]
        assert "研究假设复核" in report.sections
        assert "本周重要事件历史" in report.sections
        history = report.sections["本周重要事件历史"]["events"]
        assert any(h.get("event_id") == "EVT-p6-1" for h in history if isinstance(h, dict))
        # Soft-fail when LLM requested but missing
        report_llm = build_weekly_report(session, wid, settings=settings, use_llm=True)
        assert any("LLM" in m for m in report_llm.missing_fields)

    # Pipeline: no recollect
    result = run_weekly_pipeline(wid, settings=settings, use_llm=False)
    assert result["recollected"] is False
    assert result["week_id"] == wid

    with get_session(settings) as session:
        # Market bar unchanged
        mkt = session.scalar(
            select(MarketObservationRow).where(MarketObservationRow.symbol == "NVDA")
        )
        assert mkt is not None
        assert mkt.close == 105.0
        assert session.scalars(select(ResearchThesisRow)).first() is not None

    reset_engine_cache()
