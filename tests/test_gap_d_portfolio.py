"""Gap D: primary portfolio / watchlist daily signals with evidence binding."""

from __future__ import annotations

from datetime import date, datetime, timezone

from indusradar.config_loader import EntityConfig
from indusradar.db.models import EventEvidenceRow, EventRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.portfolio import (
    PORTFOLIO_STATUSES,
    build_entity_tracking,
    build_portfolio_section,
    suggest_portfolio_status,
)
from indusradar.reports.daily import build_daily_report
from indusradar.reports.status import NO_EVIDENCE_JUDGMENT, NOT_AVAILABLE, NOT_AVAILABLE_ZH
from indusradar.settings import Settings


def _settings(tmp_path, **kwargs) -> Settings:
    base = dict(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'gapd.db'}",
        jev_api_key="",
        llm_api_key="",
    )
    base.update(kwargs)
    return Settings(**base)


def test_suggest_portfolio_status_research_only():
    empty = suggest_portfolio_status(positive=[], negative=[], has_any_event=False)
    assert empty["portfolio_status"] == "DEFER"
    assert empty["research_only"] is True
    assert "交易" in empty["disclaimer"] or "研究" in empty["disclaimer"]

    pos = suggest_portfolio_status(
        positive=[{"traceable": True}],
        negative=[],
        has_any_event=True,
    )
    assert pos["portfolio_status"] == "ADD_WATCH"

    neg = suggest_portfolio_status(
        positive=[],
        negative=[{"traceable": True}],
        has_any_event=True,
    )
    assert neg["portfolio_status"] == "REDUCE_WATCH"

    mixed = suggest_portfolio_status(
        positive=[{"traceable": True}],
        negative=[{"traceable": True}],
        has_any_event=True,
    )
    assert mixed["portfolio_status"] == "WATCH"
    assert mixed["portfolio_status"] in PORTFOLIO_STATUSES


def test_entity_tracking_order_customer_capacity_not_available_without_evidence(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    now = datetime(2026, 12, 4, 8, 0, tzinfo=timezone.utc)
    entity = EntityConfig(name="新凯来", tracking_mode="news_only", enabled=True)

    with get_session(settings) as session:
        # Event mentions entity but NO evidence links → changes stay NOT_AVAILABLE
        session.add(
            EventRow(
                event_id="EVT-d-noev",
                title="新凯来获某订单传闻",
                summary="未证实订单",
                event_date=now,
                evidence_level="C",
                created_at=now,
                evidence_grade="E4",
                event_status="RUMOR",
                event_type="ORDER",
                impact_direction="POSITIVE",
                importance_score=5.0,
                first_seen_at=now,
                last_updated_at=now,
                entities_json='["新凯来"]',
                cluster_key="body:d-noev",
            )
        )
        from sqlalchemy import select

        rows = list(session.scalars(select(EventRow)).all())
        rec = build_entity_tracking(session, entity, rows)
        assert rec["entity"] == "新凯来"
        assert rec["order_change"]["status"] == NOT_AVAILABLE
        assert rec["order_change"]["value"] is None
        assert rec["customer_change"]["status"] == NOT_AVAILABLE
        assert rec["capacity_change"]["status"] == NOT_AVAILABLE
        # Positive signal exists but not traceable without evidence
        assert rec["new_positive_signals"]
        assert rec["new_positive_signals"][0]["traceable"] is False
        assert rec["portfolio_status"] == "HOLD"  # event present, no traceable dir combo
        assert rec["portfolio_status_meta"]["research_only"] is True

    reset_engine_cache()


def test_entity_tracking_traceable_positive_order(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    now = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)
    entity = EntityConfig(
        name="寅谱",
        aliases=["Yinpu"],
        tracking_mode="news_only",
        enabled=True,
    )

    with get_session(settings) as session:
        session.add(
            EventRow(
                event_id="EVT-d-order",
                title="寅谱获推理 SSD 大单",
                summary="公开披露确认订单金额与交付节奏",
                event_date=now,
                evidence_level="A",
                created_at=now,
                evidence_grade="E1",
                event_status="CONFIRMED",
                event_type="ORDER",
                impact_direction="POSITIVE",
                importance_score=8.0,
                first_seen_at=now,
                last_updated_at=now,
                entities_json='["寅谱"]',
                cluster_key="body:d-order",
            )
        )
        session.add(
            EventEvidenceRow(
                event_id="EVT-d-order",
                document_id="dochash_yinpu_order01",
                evidence_role="primary",
                evidence_grade="E1",
                evidence_excerpt="公司公告确认订单",
                source_relationship="original",
                created_at=now,
            )
        )
        from sqlalchemy import select

        rows = list(session.scalars(select(EventRow)).all())
        rec = build_entity_tracking(session, entity, rows)
        assert rec["order_change"]["status"] == "ok"
        assert rec["order_change"]["evidence_refs"]
        assert "EVT-d-order" in rec["order_change"]["event_ids"]
        assert rec["customer_change"]["status"] == NOT_AVAILABLE
        assert rec["new_positive_signals"][0]["traceable"] is True
        assert rec["portfolio_status"] == "ADD_WATCH"
        assert "evidence" in rec["evidence_refs"][0].lower() or "grade=" in rec["evidence_refs"][0]

        section = build_portfolio_section(
            session,
            rows,
            entities=[entity, EntityConfig(name="算苗", enabled=True)],
            period_new=[],
            ongoing=[],
        )
        assert "寅谱" in section["观察池"]
        assert any("寅谱" in str(x) for x in section["今日新增正面信号"])
        assert section["今日新增负面信号"] == [NO_EVIDENCE_JUDGMENT]
        assert any("order_change" in str(x) for x in section["估值/订单/客户/产能最新变化"])
        assert section["当日配置判断"]["research_only"] is True
        statuses = {s["entity"]: s["portfolio_status"] for s in section["当日配置判断"]["statuses"]}
        assert statuses["寅谱"] == "ADD_WATCH"
        assert statuses["算苗"] == "DEFER"
        suan = next(x for x in section["分标的线索"] if x["entity"] == "算苗")
        assert suan["order_change"]["display"] == NOT_AVAILABLE_ZH or suan["status"] == NOT_AVAILABLE

    reset_engine_cache()


def test_daily_section4_portfolio_gap_d(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 4)
    now = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)

    with get_session(settings) as session:
        session.add(
            EventRow(
                event_id="EVT-d-cap",
                title="新凯来产能爬坡进展",
                summary="设备产线产能扩张",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E2",
                event_status="REPORTED",
                event_type="CAPACITY_EXPANSION",
                impact_direction="POSITIVE",
                importance_score=7.0,
                first_seen_at=now,
                last_updated_at=now,
                entities_json='["新凯来"]',
                cluster_key="body:d-cap",
            )
        )
        session.add(
            EventEvidenceRow(
                event_id="EVT-d-cap",
                document_id="dochash_xkl_cap01xx",
                evidence_role="primary",
                evidence_grade="E2",
                evidence_excerpt="产能扩张公开报道",
                source_relationship="original",
                created_at=now,
            )
        )
        report = build_daily_report(session, day, settings=settings, use_llm=False)
        assert report.prompt_version == "daily_outline_v9"
        port = report.sections["4_一级组合标的投资跟踪"]
        assert isinstance(port["当日配置判断"], dict)
        assert port["当日配置判断"]["research_only"] is True
        clues = port["分标的线索"]
        assert len(clues) >= 1
        xkl = next((c for c in clues if c["entity"] == "新凯来"), None)
        assert xkl is not None
        assert xkl["capacity_change"]["status"] == "ok"
        assert xkl["capacity_change"]["evidence_refs"]
        assert xkl["portfolio_status"] in PORTFOLIO_STATUSES
        quality = report.sections["7_研究数据质量与证据完整性"]
        quality_note = quality.get("note") or quality.get("display") or ""
        assert "研究" in quality_note or "覆盖" in quality_note
        assert "research_coverage" in quality
        xkl_thesis = next(
            (c for c in clues if c["entity"] == "新凯来"), None
        )
        assert xkl_thesis is not None
        assert xkl_thesis["thesis_status"] in {
            "STRENGTHENING",
            "WEAKENING",
            "UNCHANGED",
            "UNDETERMINED",
            "INVALIDATED",
        }

    reset_engine_cache()
