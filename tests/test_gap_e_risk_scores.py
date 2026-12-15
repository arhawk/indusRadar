"""Gap E: four risk scores via Python rules + Jev class + GPT explain (evidence-gated)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from indusradar.db.models import (
    EventEvidenceRow,
    EventRow,
    MacroObservationRow,
)
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.reports.daily import build_daily_report
from indusradar.reports.status import NOT_AVAILABLE
from indusradar.risk_scores import (
    RULE_VERSION,
    W_IMPACT,
    W_PROBABILITY,
    build_daily_risk_section,
    score_fed_liquidity,
    score_risk,
)
from indusradar.settings import Settings


def _settings(tmp_path, **kwargs) -> Settings:
    base = dict(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'gape.db'}",
        jev_api_key="",
        llm_api_key="",
    )
    base.update(kwargs)
    return Settings(**base)


def _add_evidence(session, event_id: str, now: datetime) -> None:
    session.add(
        EventEvidenceRow(
            event_id=event_id,
            document_id=f"doc-{event_id}-hash0001",
            evidence_role="primary",
            evidence_grade="E2",
            evidence_excerpt="official excerpt",
            source_relationship="original",
            created_at=now,
        )
    )


def test_cut_risk_not_available_without_evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    now = datetime(2026, 12, 4, 8, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        session.add(
            EventRow(
                event_id="EVT-e-noev",
                title="出口管制传闻升级",
                summary="市场流传实体清单扩大",
                event_date=now,
                evidence_level="D",
                created_at=now,
                evidence_grade="E4",
                event_status="RUMOR",
                event_type="EXPORT_RESTRICTION",
                primary_topic="EXPORT_CONTROL",
                impact_direction="NEGATIVE",
                importance_score=6.0,
                first_seen_at=now,
                last_updated_at=now,
            )
        )
        rows = list(session.scalars(select(EventRow)).all())
        result = score_risk(session, rows, "overseas_cut", as_of=date(2026, 12, 4))
        assert result.score is None
        assert result.score_status == NOT_AVAILABLE
        assert result.probability_score is None
        assert result.impact_score is None


def test_cut_risk_scored_with_evidence_and_separate_dimensions(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    now = datetime(2026, 12, 4, 8, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        session.add(
            EventRow(
                event_id="EVT-e-cut",
                title="BIS 更新实体清单扩大出口管制",
                summary="正式文件扩大高端设备限制",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E2",
                event_status="REPORTED",
                event_type="EXPORT_RESTRICTION",
                primary_topic="EXPORT_CONTROL",
                impact_direction="NEGATIVE",
                importance_score=8.0,
                first_seen_at=now,
                last_updated_at=now,
                jev_summary_json=(
                    '{"J07_RISK_TYPE":{"result":{"risk_type":"EXPORT_CONTROL_RISK"}}}'
                ),
            )
        )
        _add_evidence(session, "EVT-e-cut", now)
        rows = list(session.scalars(select(EventRow)).all())
        result = score_risk(session, rows, "overseas_cut", as_of=date(2026, 12, 4))
        assert result.score_status == "SCORED"
        assert result.score is not None
        assert 0.0 <= result.score <= 10.0
        assert result.probability_score is not None
        assert result.impact_score is not None
        # Documented weights
        expected = round(
            W_PROBABILITY * result.probability_score
            + W_IMPACT * result.impact_score,
            1,
        )
        assert result.score == expected
        assert "EXPORT_CONTROL_RISK" in result.jev_classifications
        assert result.evidence_refs
        assert result.rule_version == RULE_VERSION


def test_fed_liquidity_uses_macro_deltas(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    as_of = date(2026, 12, 4)
    now = datetime(2026, 12, 4, 8, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        for series, name, unit, v0, v1 in (
            ("DGS2", "US 2Y", "percent", 4.0, 4.30),  # +30bp tighten
            ("DGS10", "US 10Y", "percent", 4.2, 4.40),
            ("DTWEXBGS", "USD index", "index", 100.0, 101.5),
        ):
            session.add(
                MacroObservationRow(
                    series_id=series,
                    name=name,
                    observation_date=as_of - timedelta(days=7),
                    value=v0,
                    unit=unit,
                    provider="fred_csv",
                    source_id="fred",
                    fetched_at=now,
                )
            )
            session.add(
                MacroObservationRow(
                    series_id=series,
                    name=name,
                    observation_date=as_of,
                    value=v1,
                    unit=unit,
                    provider="fred_csv",
                    source_id="fred",
                    fetched_at=now,
                )
            )
        result = score_fed_liquidity(session, [], as_of=as_of)
        assert result.score_status == "SCORED"
        assert result.score is not None
        assert result.score >= 5.0  # tightening → elevated vs quiet baseline
        assert any(r.startswith("macro:DGS2") for r in result.evidence_refs)


def test_fed_liquidity_not_available_without_macro_or_events(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    with get_session(settings) as session:
        result = score_fed_liquidity(session, [], as_of=date(2026, 12, 4))
        assert result.score is None
        assert result.score_status == NOT_AVAILABLE


def test_order_cut_and_domestic_hedge_in_daily_section(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    now = datetime(2026, 12, 4, 8, 0, tzinfo=timezone.utc)
    day = date(2026, 12, 4)
    with get_session(settings) as session:
        session.add(
            EventRow(
                event_id="EVT-e-cutorder",
                title="北美云厂商砍单传闻坐实部分订单取消",
                summary="客户取消部分光模块订单",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E2",
                event_status="REPORTED",
                event_type="CUT_ORDER",
                impact_direction="NEGATIVE",
                importance_score=7.0,
                first_seen_at=now,
                last_updated_at=now,
            )
        )
        _add_evidence(session, "EVT-e-cutorder", now)
        session.add(
            EventRow(
                event_id="EVT-e-policy",
                title="地方专项债落地支持国产替代算力项目中标",
                summary="专项债投放与中标公告",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E2",
                event_status="CONFIRMED",
                event_type="REGULATION",
                primary_topic="MACRO",
                impact_direction="POSITIVE",
                importance_score=6.5,
                first_seen_at=now,
                last_updated_at=now,
            )
        )
        _add_evidence(session, "EVT-e-policy", now)
        rows = list(session.scalars(select(EventRow)).all())
        section = build_daily_risk_section(
            session, rows, as_of=day, settings=settings, use_llm=False
        )
        assert section["海外砍单风险"]["score_status"] == "SCORED"
        assert section["国内对冲政策力度"]["score_status"] == "SCORED"
        assert section["海外切割风险"]["score_status"] == NOT_AVAILABLE
        # Soft LLM locked fields declared
        assert "score" in section["_policy"]["soft_llm_locked_fields"]
        # No LLM key → explain not configured / NA
        assert section["海外砍单风险"]["gpt_explain_status"] in {
            "NOT_CONFIGURED",
            NOT_AVAILABLE,
        }


def test_daily_report_wires_risk_scores(tmp_path, monkeypatch):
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
        session.add(
            EventRow(
                event_id="EVT-e-daily",
                title="出口管制实体清单更新",
                summary="BIS 正式更新",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E1",
                event_status="CONFIRMED",
                event_type="EXPORT_RESTRICTION",
                primary_topic="EXPORT_CONTROL",
                impact_direction="NEGATIVE",
                importance_score=9.0,
                first_seen_at=now,
                last_updated_at=now,
            )
        )
        _add_evidence(session, "EVT-e-daily", now)
        report = build_daily_report(session, day, settings=settings, use_llm=False)
        assert report.prompt_version == "daily_outline_v9"
        risk = report.sections["5_宏观环境地缘风险与组合影响"]
        assert risk["海外切割风险"]["score_status"] == "SCORED"
        assert risk["海外切割风险"]["rule_version"] == RULE_VERSION
        # Soft LLM must not wipe scores when regenerating with soft fields
        assert isinstance(risk["海外切割风险"]["score"], (int, float))
