"""Gap F: thesis weekly CONFIRMED/WEAKENED… + deepened weekly segments (no fake ratios)."""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import select

from indusradar.db.models import (
    DailyMetricRow,
    EventEvidenceRow,
    EventRow,
    ResearchThesisRow,
    ThesisReviewRow,
)
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.reports.weekly import PROMPT_VERSION, build_weekly_report, week_id_for
from indusradar.reports.weekly_slots import RATIO_DENOMINATOR_NOTE, ratio_na, segment_sections
from indusradar.settings import Settings
from indusradar.theses import (
    REVIEW_STATUSES,
    build_cognition_iteration,
    review_theses_for_week,
    seed_theses_from_watchlist,
)


def _settings(tmp_path, **kwargs) -> Settings:
    base = dict(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'gapf.db'}",
        jev_api_key="",
        llm_api_key="",
    )
    base.update(kwargs)
    return Settings(**base)


def test_ratio_na_never_invents_denominator():
    slot = ratio_na("optical_cut_order_ratio")
    assert slot["status"] == "NOT_AVAILABLE"
    assert slot["value"] is None
    assert "分母" in slot["note"]
    assert RATIO_DENOMINATOR_NOTE in slot["note"]


def test_thesis_review_confirmed_weakened_and_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)

    with get_session(settings) as session:
        seed_theses_from_watchlist(session, settings=settings)
        session.add(
            EventRow(
                event_id="EVT-f-geo",
                title="出口管制加码 地缘切割升级",
                summary="BIS 新规强化高端切割分层",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E2",
                event_status="REPORTED",
                impact_direction="NEGATIVE",
                importance_score=8.5,
                first_seen_at=now,
                last_updated_at=now,
                primary_topic="EXPORT_CONTROL",
                event_type="EXPORT_RESTRICTION",
            )
        )
        session.add(
            EventEvidenceRow(
                event_id="EVT-f-geo",
                document_id="doc-geo-001",
                evidence_role="primary",
                evidence_grade="E2",
                evidence_excerpt="BIS 实体清单更新",
                created_at=now,
            )
        )
        events = list(session.scalars(select(EventRow)).all())
        reviews = review_theses_for_week(
            session, "2026-W49", events, settings=settings, use_llm=False
        )
        assert reviews
        assert all(r["review_status"] in REVIEW_STATUSES for r in reviews)
        geo = next(r for r in reviews if r["thesis_id"] == "note_geopolitics_layers")
        # Negative cut news supports layered-cut risk thesis → CONFIRMED
        assert geo["review_status"] == "CONFIRMED"
        assert "EVT-f-geo" in geo["event_ids"]
        assert geo["evidence_refs"]
        assert geo["confidence"] is not None
        assert geo["disclaimer"]

        n1 = session.scalars(select(ThesisReviewRow)).all()
        assert len(n1) == len(reviews)

        # Idempotent: same week re-run does not duplicate rows
        reviews2 = review_theses_for_week(
            session, "2026-W49", events, settings=settings, use_llm=False
        )
        n2 = session.scalars(select(ThesisReviewRow)).all()
        assert len(n2) == len(n1)
        assert len(reviews2) == len(reviews)

        th = session.scalar(
            select(ResearchThesisRow).where(
                ResearchThesisRow.thesis_id == "note_geopolitics_layers"
            )
        )
        assert th is not None
        assert th.last_review_status == "CONFIRMED"
    reset_engine_cache()


def test_cognition_iteration_from_thesis_reviews():
    reviews = [
        {
            "thesis_id": "t1",
            "review_status": "CONFIRMED",
            "prior_review_status": "UNCHANGED",
            "status_delta": "UNCHANGED→CONFIRMED",
            "reason": "更多支持",
            "event_ids": ["E1"],
        },
        {
            "thesis_id": "t2",
            "review_status": "WEAKENED",
            "prior_review_status": "CONFIRMED",
            "status_delta": "CONFIRMED→WEAKENED",
            "reason": "负面证据",
            "event_ids": ["E2"],
        },
        {
            "thesis_id": "t3",
            "review_status": "UNCHANGED",
            "prior_review_status": "UNCHANGED",
            "status_delta": "SAME",
            "reason": "无变化",
            "event_ids": [],
        },
    ]
    cog = build_cognition_iteration(reviews, [], history_event_ids=["E0"])
    assert cog["thesis_status_counts"]["CONFIRMED"] == 1
    assert cog["thesis_status_counts"]["WEAKENED"] == 1
    assert "t1" in cog["相对上周变化"]
    assert "t2" in cog["误区修正"]
    assert "E0" in cog["linked_event_ids"]
    assert "E1" in cog["linked_event_ids"]
    assert cog["_source"] == "thesis_registry_v1"


def test_weekly_segments_counts_not_fake_ratios(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
    day = date(2026, 12, 3)
    wid = week_id_for(day)

    with get_session(settings) as session:
        for d, close in ((date(2026, 12, 1), 100.0), (date(2026, 12, 3), 102.0)):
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
            EventRow(
                event_id="EVT-f-cut",
                title="北美客户砍单传闻核查",
                summary="公开延期线索",
                event_date=now,
                evidence_level="C",
                created_at=now,
                evidence_grade="E3",
                event_type="CUT_ORDER",
                primary_topic="OPTICAL_MODULE",
                importance_score=6.5,
                first_seen_at=now,
                last_updated_at=now,
            )
        )
        session.add(
            EventRow(
                event_id="EVT-f-policy",
                title="地方智算中心政策落地",
                summary="算力基础设施建设",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E2",
                event_type="POLICY",
                primary_topic="POLICY",
                importance_score=7.0,
                first_seen_at=now,
                last_updated_at=now,
            )
        )
        rows = list(session.scalars(select(EventRow)).all())
        segs = segment_sections(
            session, rows, [], week_start=date(2026, 11, 30), week_end=day
        )
        optical = segs["光模块&光芯片"]
        assert optical["北美客户砍单/延期真实比例"]["status"] == "NOT_AVAILABLE"
        assert optical["北美客户砍单/延期真实比例"]["value"] is None
        assert "分母" in optical["北美客户砍单/延期真实比例"]["note"]
        assert optical["砍单/延期事件条数"]["value"] == 1
        assert optical["砍单/延期事件线索"]["event_count"] == 1
        assert segs["半导体设备"]["国产替代导入比例变化"]["status"] == "NOT_AVAILABLE"
        assert segs["机器人触觉&精密制造"]["量产/良率最新数据"]["status"] == "NOT_AVAILABLE"

        report = build_weekly_report(session, wid, settings=settings, use_llm=False)
        assert report.prompt_version == "weekly_outline_v6"
        assert PROMPT_VERSION == "weekly_outline_v6"
        reviews = report.sections["研究假设复核"]["reviews"]
        assert reviews
        assert all(r["review_status"] in REVIEW_STATUSES for r in reviews)
        cog = report.sections["9_周度产业认知迭代"]
        assert "thesis_status_counts" in cog
        assert cog.get("_source") == "thesis_registry_v1"
        macro_cn = report.sections["2_全局宏观数据"]["国内端"]
        policy = macro_cn["国内算力政策落地条数"]
        assert policy["status"] == "available"
        assert policy["value"] >= 1
        # Soft LLM missing still ok
        report2 = build_weekly_report(session, wid, settings=settings, use_llm=True)
        assert any("LLM" in m for m in report2.missing_fields)
    reset_engine_cache()
