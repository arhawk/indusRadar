"""Daily report §§4–7 research upgrade acceptance tests."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from indusradar.config_loader import EntityConfig
from indusradar.db.models import EventEvidenceRow, EventRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.portfolio import build_entity_tracking, infer_thesis_status
from indusradar.reports.daily import PROMPT_VERSION, build_daily_report
from indusradar.reports.daily_slots import build_catalyst_section, build_research_quality_section
from indusradar.research_coverage import load_research_coverage
from indusradar.risk_scores import enrich_risk_slot, score_risk
from indusradar.settings import Settings


def _settings(tmp_path, **kwargs) -> Settings:
    base = dict(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'research_sec.db'}",
        jev_api_key="",
        llm_api_key="",
    )
    base.update(kwargs)
    return Settings(**base)


def test_prompt_version_v9():
    assert PROMPT_VERSION == "daily_outline_v9"


def test_thesis_no_events_is_undetermined_not_unchanged():
    out = infer_thesis_status(
        matched=[],
        supporting_ids=[],
        contradicting_ids=[],
        traceable_positive=0,
        traceable_negative=0,
    )
    assert out["thesis_status"] == "UNDETERMINED"
    assert out["thesis_status"] != "UNCHANGED"


def test_thesis_conflict_not_strengthening(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    now = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
    entity = EntityConfig(name="新凯来", enabled=True)

    with get_session(settings) as session:
        session.add(
            EventRow(
                event_id="EVT-rs-pos",
                title="新凯来获大订单",
                summary="正面订单",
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
                entities_json='["新凯来"]',
                cluster_key="body:rs-pos",
            )
        )
        session.add(
            EventRow(
                event_id="EVT-rs-neg",
                title="新凯来客户砍单",
                summary="负面砍单",
                event_date=now,
                evidence_level="A",
                created_at=now,
                evidence_grade="E1",
                event_status="CONFIRMED",
                event_type="CUT_ORDER",
                impact_direction="NEGATIVE",
                importance_score=8.0,
                first_seen_at=now,
                last_updated_at=now,
                entities_json='["新凯来"]',
                cluster_key="body:rs-neg",
            )
        )
        for eid in ("EVT-rs-pos", "EVT-rs-neg"):
            session.add(
                EventEvidenceRow(
                    event_id=eid,
                    document_id=f"dochash_{eid}",
                    evidence_role="primary",
                    evidence_grade="E1",
                    evidence_excerpt="独立来源",
                    source_relationship="original",
                    created_at=now,
                )
            )
        from sqlalchemy import select

        rows = list(session.scalars(select(EventRow)).all())
        rec = build_entity_tracking(session, entity, rows)
        assert rec["thesis_status"] == "UNDETERMINED"
        assert "冲突" in rec["thesis_change_reason"]
        assert rec["supporting_evidence_ids"]
        assert rec["contradicting_evidence_ids"]


def test_thesis_no_news_entity_undetermined(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    entity = EntityConfig(name="无新闻公司", enabled=True)
    with get_session(settings) as session:
        rec = build_entity_tracking(session, entity, [])
        assert rec["thesis_status"] == "UNDETERMINED"


def test_risk_no_company_evidence_empty_exposure(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 4)
    now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
    entity = EntityConfig(name="寅谱", enabled=True)

    with get_session(settings) as session:
        session.add(
            EventRow(
                event_id="EVT-rs-export",
                title="美国扩大出口管制范围",
                summary="出口管制升级影响半导体设备",
                event_date=now,
                evidence_level="A",
                created_at=now,
                evidence_grade="E1",
                event_status="CONFIRMED",
                event_type="EXPORT_RESTRICTION",
                impact_direction="NEGATIVE",
                importance_score=9.0,
                first_seen_at=now,
                last_updated_at=now,
                entities_json="[]",
                cluster_key="body:rs-export",
            )
        )
        session.add(
            EventEvidenceRow(
                event_id="EVT-rs-export",
                document_id="dochash_export01xxxxxx",
                evidence_role="primary",
                evidence_grade="E1",
                evidence_excerpt="官方出口管制",
                source_relationship="original",
                created_at=now,
            )
        )
        from sqlalchemy import select

        rows = list(session.scalars(select(EventRow)).all())
        result = score_risk(session, rows, "overseas_cut", as_of=day)
        slot = result.as_slot()
        enriched = enrich_risk_slot(
            session, rows, "overseas_cut", slot, as_of=day, entities=[entity]
        )
        assert enriched["portfolio_exposure"] == []
        assert enriched.get("pending_verification")
        assert "公司" in enriched["pending_verification"] or "行业" in enriched["pending_verification"]
        assert "transmission_mechanism" in enriched
        assert enriched["score_change"] is None or isinstance(enriched["score_change"], float)
        # GPT must not invent mid score when unscored — score stays rule output
        if enriched["score"] is None:
            assert enriched["score_status"] != "SCORED"


def test_catalyst_no_default_tomorrow_and_null_date(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 4)
    now = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)

    with get_session(settings) as session:
        # Past high-importance headline — must NOT become dated tomorrow catalyst
        session.add(
            EventRow(
                event_id="EVT-rs-past",
                title="昨日英伟达大涨催化光模块",
                summary="已发生行情新闻",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E2",
                event_status="REPORTED",
                event_type="PRICE_CHANGE",
                impact_direction="POSITIVE",
                importance_score=8.0,
                first_seen_at=now,
                last_updated_at=now,
                entities_json="[]",
                cluster_key="body:rs-past",
            )
        )
        # Stage window without firm date
        session.add(
            EventRow(
                event_id="EVT-rs-sample",
                title="某厂商启动客户送样认证",
                summary="进入送样与认证阶段",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E2",
                event_status="REPORTED",
                event_type="CUSTOMER_VALIDATION",
                impact_direction="POSITIVE",
                importance_score=7.0,
                first_seen_at=now,
                last_updated_at=now,
                entities_json='["新凯来"]',
                cluster_key="body:rs-sample",
            )
        )
        session.add(
            EventEvidenceRow(
                event_id="EVT-rs-sample",
                document_id="dochash_sample01xxxxx",
                evidence_role="primary",
                evidence_grade="E2",
                evidence_excerpt="送样",
                source_relationship="original",
                created_at=now,
            )
        )
        # Dated future earnings
        future = day + timedelta(days=20)
        session.add(
            EventRow(
                event_id="EVT-rs-earn",
                title=f"公司将于{future.year}年{future.month}月{future.day}日发布财报",
                summary="业绩会安排",
                event_date=now,
                evidence_level="A",
                created_at=now,
                evidence_grade="E1",
                event_status="CONFIRMED",
                event_type="FINANCIAL_RESULT",
                impact_direction="NEUTRAL",
                importance_score=7.0,
                first_seen_at=now,
                last_updated_at=now,
                entities_json="[]",
                cluster_key="body:rs-earn",
            )
        )
        from sqlalchemy import select

        rows = list(session.scalars(select(EventRow)).all())
        sec = build_catalyst_section(
            session, rows, as_of=day, entity_names=["新凯来"]
        )
        assert isinstance(sec["catalysts"], list)
        assert sec["monitoring_metrics"]
        for c in sec["catalysts"]:
            assert "明天" not in (c.get("expected_date") or "")
            if c["catalyst_type"] == "WINDOW":
                assert c["expected_date"] is None
            if c["catalyst_type"] == "DATED":
                assert c["expected_date"] == future.isoformat()
        # Empty catalysts → display_note present when no items
        empty = build_catalyst_section(session, [], as_of=day, entity_names=[])
        assert empty["catalysts"] == []
        assert empty["display_note"]
        assert empty["monitoring_metrics"]


def test_research_coverage_denominator_from_config(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    cov = load_research_coverage()
    assert cov.industry_hard_slots
    assert len(cov.industry_hard_slots) >= 4

    with get_session(settings) as session:
        quality = build_research_quality_section(
            session,
            as_of=date(2026, 12, 4),
            event_rows=[],
            industry={"光模块": {}},
            missing=["行情历史不足"],
            market_as_of={},
            price_basis="test",
            macro_providers=[],
            source_health_lines=[],
            gpt_depth_tally={},
            entities_enabled=2,
            entities_expected=5,
        )
        assert quality["research_coverage"]["entities_covered"] == 2
        assert quality["research_coverage"]["entities_expected"] == 5
        assert quality["research_coverage"]["industry_slots_expected"] == len(
            cov.industry_hard_slots
        )
        assert quality["evidence_distribution"]
        assert quality["conclusion_limitations"]
        assert any("行情" in x or "CapEx" in x or "1.6T" in x for x in quality["conclusion_limitations"])


def test_daily_report_section_keys_and_structure(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 4)

    with get_session(settings) as session:
        report = build_daily_report(session, day, settings=settings, use_llm=False)
        assert report.prompt_version == "daily_outline_v9"
        assert "4_一级组合标的投资跟踪" in report.sections
        assert "5_宏观环境地缘风险与组合影响" in report.sections
        assert "6_未来催化事件与关键观察" in report.sections
        assert "7_研究数据质量与证据完整性" in report.sections
        # Legacy keys absent
        assert "4_一级组合标的当日跟踪" not in report.sections
        assert "6_明日重点催化与观察清单" not in report.sections

        port = report.sections["4_一级组合标的投资跟踪"]
        assert "投资逻辑状态汇总" in port
        assert isinstance(port["分标的线索"], list)

        risk = report.sections["5_宏观环境地缘风险与组合影响"]
        for label in ("海外切割风险", "美联储流动性风险", "海外砍单风险", "国内对冲政策力度"):
            assert label in risk
            slot = risk[label]
            assert "transmission_mechanism" in slot
            assert "portfolio_exposure" in slot
            assert "score_change" in slot

        cats = report.sections["6_未来催化事件与关键观察"]
        assert isinstance(cats, dict)
        assert "catalysts" in cats
        assert "monitoring_metrics" in cats

        quality = report.sections["7_研究数据质量与证据完整性"]
        assert "research_coverage" in quality
        assert "evidence_distribution" in quality
        assert "conclusion_limitations" in quality
