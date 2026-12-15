"""Gap C: GPT deep analysis → daily §1 conclusions with evidence binding."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

from sqlalchemy import select

from indusradar.db.models import EventEvidenceRow, EventRow, GptAnalysisRow, RawDocumentRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.gpt.deep_analysis import run_deep_analysis, should_run_deep_analysis
from indusradar.reports.daily import build_daily_report
from indusradar.reports.daily_slots import core_from_gpt, high_ei_candidates
from indusradar.reports.status import NO_EVIDENCE_JUDGMENT, NOT_AVAILABLE_ZH
from indusradar.settings import Settings


def _settings(tmp_path, **kwargs) -> Settings:
    base = dict(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'gapc.db'}",
        jev_api_key="",
        llm_api_key="",
    )
    base.update(kwargs)
    return Settings(**base)


def test_no_evidence_skips_deep_analysis(tmp_path, monkeypatch):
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
                event_id="EVT-no-ev",
                title="高重要性但无证据",
                summary="缺少证据链接",
                event_date=now,
                evidence_level="A",
                created_at=now,
                evidence_grade="E1",
                importance_score=8.5,
                event_status="REPORTED",
                first_seen_at=now,
                last_updated_at=now,
                cluster_key="body:noev",
            )
        )
        ev = session.scalar(select(EventRow).where(EventRow.event_id == "EVT-no-ev"))
        assert ev is not None
        assert should_run_deep_analysis(
            evidence_grade="E1", importance_score=8.5
        )[0] is True
        outcome = run_deep_analysis(session, ev, docs=[], settings=settings)
        assert outcome.status == "skipped"
        assert outcome.reason == "no_evidence"
        row = session.scalar(select(GptAnalysisRow))
        assert row is not None
        assert row.status == "skipped"
        payload = json.loads(row.analysis_json)
        assert payload["status"] == "NOT_AVAILABLE"
        assert ev.gpt_upgraded is False

    reset_engine_cache()


def test_core_from_gpt_binds_evidence_and_rejects_ungrounded(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    now = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
    day = date(2026, 12, 4)
    doc_hash = "dochashgapc001234567890"

    with get_session(settings) as session:
        session.add(
            RawDocumentRow(
                title="BIS 实体清单更新",
                summary="美国商务部更新实体清单",
                content="Official BIS entity list update for semiconductor equipment.",
                url="https://example.test/bis",
                publisher="BIS",
                published_at=now,
                fetched_at=now,
                source_id="test",
                source_tier="A",
                source_category="official",
                document_type="policy",
                content_hash=doc_hash,
                url_hash=doc_hash,
                body_hash="bodygapc001",
                raw_metadata_json="{}",
                is_mock=False,
            )
        )
        session.add(
            EventRow(
                event_id="EVT-gapc-1",
                title="出口管制升级",
                summary="BIS 更新实体清单影响先进制程设备",
                event_date=now,
                evidence_level="A",
                created_at=now,
                evidence_grade="E1",
                importance_score=8.0,
                event_status="CONFIRMED",
                event_type="EXPORT_RESTRICTION",
                primary_topic="EXPORT_CONTROL",
                impact_direction="NEGATIVE",
                first_seen_at=now,
                last_updated_at=now,
                cluster_key="body:gapc1",
                gpt_upgraded=True,
            )
        )
        session.add(
            EventEvidenceRow(
                event_id="EVT-gapc-1",
                document_id=doc_hash,
                evidence_role="primary",
                evidence_grade="E1",
                evidence_excerpt="BIS entity list update",
                source_relationship="original",
                created_at=now,
            )
        )
        analysis = {
            "summary": "出口管制收紧传导至先进制程设备供给",
            "chain_impact": [
                {
                    "segment": "equipment",
                    "direction": "NEGATIVE",
                    "mechanism": "许可延迟压制设备出货节奏",
                    "confidence": "medium",
                    "evidence_ids": [doc_hash],
                },
                {
                    "segment": "invented",
                    "direction": "POSITIVE",
                    "mechanism": "无证据编造项应被丢弃",
                    "evidence_ids": [],
                },
            ],
            "expectation_gap": {
                "consensus": "市场预期管制力度持平",
                "new_info": "实体清单扩围",
                "gap_assessment": "实际管制范围超此前一致预期",
                "evidence_ids": [doc_hash],
            },
            "risk_explain": [
                {
                    "risk_type": "export_control",
                    "severity": "high",
                    "mechanism": "海外切割风险上升",
                    "evidence_ids": [doc_hash],
                }
            ],
            "evidence_refs": [
                {
                    "document_id": doc_hash,
                    "excerpt": "BIS entity list update",
                    "role": "primary",
                }
            ],
            "open_questions": [],
        }
        session.add(
            GptAnalysisRow(
                event_id="EVT-gapc-1",
                analysis_type="deep_research",
                prompt_version="gpt_deep_v1",
                model_name="test-model",
                analysis_json=json.dumps(analysis, ensure_ascii=False),
                evidence_refs=json.dumps(analysis["evidence_refs"], ensure_ascii=False),
                created_at=now,
                status="ok",
            )
        )

        rows = list(session.scalars(select(EventRow)).all())
        assert high_ei_candidates(rows)
        core = core_from_gpt(session, rows)
        assert "核心驱动" in core
        assert "EVT-gapc-1" in core["核心驱动"]
        assert "evidence:" in core["核心驱动"]
        assert "实际管制范围超此前一致预期" in core["当日最大超预期点"]
        assert "海外切割风险上升" in core["当日最大利空点"]
        depth = core["GPT深度分析"]
        assert isinstance(depth, list) and depth
        assert depth[0]["status"] == "ok"
        assert depth[0]["evidence_refs"]
        assert any("equipment" in c for c in depth[0]["chain_impact"])
        assert not any("invented" in c for c in depth[0]["chain_impact"])

        report = build_daily_report(session, day, settings=settings, use_llm=False)
        section = report.sections["1_当日核心结论"]
        assert section["GPT深度分析"]
        assert section["核心驱动"] != "暂无可靠公开数据"
        assert "evidence:" in section["核心驱动"]
        assert report.prompt_version == "daily_outline_v9"
        quality = report.sections["7_研究数据质量与证据完整性"]
        note = quality.get("note") or ""
        assert "evidence" in note.lower() or "证据" in note or "research_coverage" in quality

    reset_engine_cache()


def test_core_from_gpt_no_gap_evidence_is_honest(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    now = datetime(2026, 12, 4, 11, 0, tzinfo=timezone.utc)

    with get_session(settings) as session:
        session.add(
            EventRow(
                event_id="EVT-gapc-hi",
                title="高重要性候选但分析不足",
                summary="gate passes but no ok gpt payload",
                event_date=now,
                evidence_level="B",
                created_at=now,
                evidence_grade="E2",
                importance_score=7.5,
                event_status="REPORTED",
                first_seen_at=now,
                last_updated_at=now,
                cluster_key="body:gapc-hi",
                gpt_upgraded=False,
            )
        )
        session.add(
            EventEvidenceRow(
                event_id="EVT-gapc-hi",
                document_id="dochashonly",
                evidence_role="supporting",
                evidence_grade="E2",
                evidence_excerpt="thin excerpt",
                source_relationship="original",
                created_at=now,
            )
        )
        rows = list(session.scalars(select(EventRow)).all())
        core = core_from_gpt(session, rows)
        assert core["当日最大超预期点"] == NO_EVIDENCE_JUDGMENT
        depth = core["GPT深度分析"]
        assert depth[0]["status"] == "NOT_AVAILABLE"
        assert NOT_AVAILABLE_ZH in depth[0]["display"] or "不可用" in depth[0]["display"]

    reset_engine_cache()
