"""Phase 4: event library clustering, evidence links, selective GPT, soft-fail."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import select

from indusradar.db.models import (
    EventEvidenceRow,
    EventRow,
    GptAnalysisRow,
    MarketObservationRow,
    RawDocumentRow,
)
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.event_library import build_events_from_documents, cluster_documents, title_fingerprint
from indusradar.gpt.deep_analysis import should_run_deep_analysis
from indusradar.settings import Settings


def _settings(tmp_path, **kwargs) -> Settings:
    base = dict(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'p4.db'}",
        jev_api_key="",
        llm_api_key="",
    )
    base.update(kwargs)
    return Settings(**base)


def _doc(
    *,
    title: str,
    content_hash: str,
    body_hash: str | None = None,
    reprint_of: str | None = None,
    url: str | None = None,
    tier: str = "C",
) -> RawDocumentRow:
    now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
    return RawDocumentRow(
        title=title,
        summary=f"summary for {title}",
        content=f"body of {title}",
        url=url or f"https://example.test/{content_hash}",
        publisher="TestWire",
        published_at=now,
        fetched_at=now,
        source_id="test",
        source_tier=tier,
        source_category="professional_media",
        document_type="news",
        content_hash=content_hash,
        url_hash=content_hash,
        body_hash=body_hash,
        reprint_of_hash=reprint_of,
        raw_metadata_json="{}",
        is_mock=False,
    )


def test_title_fingerprint_stable():
    a = title_fingerprint("英伟达 HBM 订单加码！！")
    b = title_fingerprint("英伟达  HBM  订单加码")
    assert a == b


def test_cluster_reprints_into_one():
    canon = _doc(title="Order win", content_hash="h1", body_hash="samebody")
    reprint = _doc(
        title="Order win (reprint)",
        content_hash="h2",
        body_hash="samebody",
        reprint_of="h1",
    )
    other = _doc(title="Unrelated policy", content_hash="h3", body_hash="other")
    clusters = cluster_documents([canon, reprint, other])
    assert len(clusters) == 2
    sizes = sorted(len(v) for v in clusters.values())
    assert sizes == [1, 2]


def test_gpt_gate_high_evidence_only():
    assert should_run_deep_analysis(evidence_grade="E1", importance_score=7.0)[0] is True
    assert should_run_deep_analysis(evidence_grade="E3", importance_score=7.5)[0] is True
    assert should_run_deep_analysis(evidence_grade="E5", importance_score=2.0)[0] is False
    assert should_run_deep_analysis(evidence_grade="E5", importance_score=9.5)[0] is True
    assert should_run_deep_analysis(
        evidence_grade="E4", importance_score=5.0, event_status="CONFLICTED"
    )[0] is True
    assert should_run_deep_analysis(evidence_grade="E2", importance_score=None)[0] is False


def test_build_events_soft_fail_without_keys(monkeypatch, tmp_path):
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("INDUSRADAR_JEV_API_KEY", raising=False)
    monkeypatch.delenv("INDUSRADAR_LLM_API_KEY", raising=False)
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)

    # Seed market row to assert Phase 4 never mutates it
    market_before = None
    with get_session(settings) as session:
        session.add(
            MarketObservationRow(
                symbol="000001.SS",
                display_name="SSE",
                market="CN",
                trade_date=datetime(2026, 12, 3).date(),
                timezone="Asia/Shanghai",
                close=3000.0,
                provider="test",
                source_id="test",
                fetched_at=datetime(2026, 12, 3, tzinfo=timezone.utc),
            )
        )
        canon = _doc(title="Official tender win", content_hash="d1", body_hash="b1", tier="A")
        reprint = _doc(
            title="Tender win reprint",
            content_hash="d2",
            body_hash="b1",
            reprint_of="d1",
            tier="C",
        )
        session.add_all([canon, reprint])

    with get_session(settings) as session:
        market_before = session.scalar(
            select(MarketObservationRow).where(MarketObservationRow.symbol == "000001.SS")
        )
        assert market_before is not None
        close_before = market_before.close

        result = build_events_from_documents(
            session,
            datetime(2026, 12, 3).date(),
            settings=settings,
            lookback_days=5,
            run_gpt=True,
        )
        assert result.clusters == 1
        assert result.events_created == 1
        assert result.evidence_links == 2  # primary + reprint
        # Free default Jev model is keyless (configured=True); paid models need a key.
        # Soft-fail still forbids invented GPT upgrades when gate/evidence/keys fail.
        assert result.gpt_ok == 0
        assert result.gpt_error == 0

        events = list(session.scalars(select(EventRow)).all())
        assert len(events) == 1
        ev = events[0]
        assert ev.cluster_key
        assert ev.evidence_grade in {None, "UNKNOWN"} or ev.evidence_grade.startswith("E")
        links = list(session.scalars(select(EventEvidenceRow)).all())
        assert len(links) == 2
        roles = {lnk.evidence_role for lnk in links}
        assert "primary" in roles
        assert "reprint" in roles

        market_after = session.scalar(
            select(MarketObservationRow).where(MarketObservationRow.symbol == "000001.SS")
        )
        assert market_after is not None
        assert market_after.close == close_before

    reset_engine_cache()


def test_selective_gpt_persists_when_forced_gate(monkeypatch, tmp_path):
    """With LLM missing, gated candidate soft-records not_configured in gpt_analyses."""
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)

    with get_session(settings) as session:
        now = datetime(2026, 12, 3, tzinfo=timezone.utc)
        session.add(
            EventRow(
                event_id="EVT-testgpt",
                title="High importance order",
                summary="Company announced major order",
                evidence_level="A",
                created_at=now,
                evidence_grade="E1",
                importance_score=8.0,
                event_status="CONFIRMED",
                first_seen_at=now,
                last_updated_at=now,
                cluster_key="body:x",
                gpt_upgraded=False,
            )
        )
        from indusradar.gpt.deep_analysis import run_deep_analysis

        ev = session.scalar(select(EventRow).where(EventRow.event_id == "EVT-testgpt"))
        assert ev is not None
        # No evidence docs/links → honest skip (NOT_AVAILABLE), never invent analysis
        outcome = run_deep_analysis(session, ev, docs=[], settings=settings)
        assert outcome.status == "skipped"
        assert outcome.reason == "no_evidence"
        rows = list(session.scalars(select(GptAnalysisRow)).all())
        assert len(rows) == 1
        assert rows[0].status == "skipped"
        payload = json.loads(rows[0].analysis_json)
        assert payload.get("status") == "NOT_AVAILABLE"
        assert "skip_reason" in payload or "open_questions" in payload

    reset_engine_cache()
