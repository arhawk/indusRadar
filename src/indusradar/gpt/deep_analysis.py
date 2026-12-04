"""Selective GPT deep analysis — high importance / evidence only.

Never mutates ``market_observations`` / ``daily_metrics`` / other raw market rows.
Soft-fails when ``INDUSRADAR_LLM_API_KEY`` is missing.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from indusradar.db.models import EventEvidenceRow, EventRow, GptAnalysisRow, RawDocumentRow
from indusradar.settings import Settings, get_settings

PROMPT_VERSION = "gpt_deep_v1"

SYSTEM = (
    "你是产业深度研究助手。只能依据提供的事件摘要与证据文档作答，"
    "不得编造未出现的数字、订单金额、客户名称或价格点位。"
    "事实 / 传闻 / 推断必须分开标记。无证据时字段填 null 或 UNKNOWN，并写入 open_questions。"
    "只返回 JSON 对象。"
)

# Importance 0–10 ≈ I1..I5 bands; gate prefers E1–E3 + high I (master §16).
_HIGH_EVIDENCE = frozenset({"E1", "E2", "E3"})
_OFFICIAL_EVIDENCE = frozenset({"E1", "E2"})


def should_run_deep_analysis(
    *,
    evidence_grade: str | None,
    importance_score: float | None,
    event_status: str | None = None,
) -> tuple[bool, str]:
    """Return (upgrade?, reason). Low E/I → archive only; CONFLICTED always upgrades."""
    grade = (evidence_grade or "UNKNOWN").upper()
    status = (event_status or "UNKNOWN").upper()
    score = importance_score

    if status == "CONFLICTED":
        return True, "conflicted_multi_source"
    if grade == "E5" and (score is None or score < 9.0):
        return False, "weak_evidence_archive_only"
    if score is None:
        return False, "importance_unknown"
    if grade in _OFFICIAL_EVIDENCE and score >= 6.0:
        return True, "official_evidence_high_importance"
    if grade in _HIGH_EVIDENCE and score >= 7.0:
        return True, "high_evidence_high_importance"
    if score >= 9.0:
        return True, "extreme_importance"
    return False, "below_gpt_gate"


@dataclass
class DeepAnalysisOutcome:
    status: str  # ok | skipped | not_configured | error
    reason: str
    analysis: dict[str, Any] | None = None
    model_name: str | None = None
    row_id: int | None = None
    errors: list[str] = field(default_factory=list)


def has_evidence_for_analysis(
    session: Session,
    event_id: str,
    docs: list[RawDocumentRow] | None = None,
) -> tuple[bool, str]:
    """Deep analysis requires at least one linked evidence doc or provided doc payload."""
    if docs:
        return True, "docs_provided"
    from sqlalchemy import select

    link = session.scalar(
        select(EventEvidenceRow).where(EventEvidenceRow.event_id == event_id).limit(1)
    )
    if link is not None:
        return True, "evidence_link"
    return False, "no_evidence"


def run_deep_analysis(
    session: Session,
    event: EventRow,
    *,
    docs: list[RawDocumentRow] | None = None,
    settings: Settings | None = None,
    force: bool = False,
) -> DeepAnalysisOutcome:
    """Run GPT deep analysis for one event when gate passes. Soft-fail without LLM key.

    No evidence docs/links → skip honestly (NOT_AVAILABLE); never invent analysis.
    """
    settings = settings or get_settings()
    upgrade, reason = should_run_deep_analysis(
        evidence_grade=event.evidence_grade or event.evidence_level,
        importance_score=event.importance_score,
        event_status=event.event_status,
    )
    if not force and not upgrade:
        return DeepAnalysisOutcome(status="skipped", reason=reason)

    ok_evidence, evidence_reason = has_evidence_for_analysis(session, event.event_id, docs)
    if not ok_evidence:
        _persist_skip(
            session,
            event.event_id,
            status="skipped",
            reason="no_evidence",
            analysis={
                "gate_reason": reason,
                "status": "NOT_AVAILABLE",
                "open_questions": ["no_evidence_for_deep_analysis"],
                "summary": None,
                "chain_impact": [],
                "expectation_gap": None,
                "risk_explain": [],
            },
        )
        return DeepAnalysisOutcome(
            status="skipped",
            reason=evidence_reason,
        )

    if not settings.llm_configured:
        _persist_skip(
            session,
            event.event_id,
            status="not_configured",
            reason="INDUSRADAR_LLM_API_KEY missing",
            analysis={"gate_reason": reason, "open_questions": ["llm_not_configured"]},
        )
        return DeepAnalysisOutcome(
            status="not_configured",
            reason="INDUSRADAR_LLM_API_KEY missing",
        )

    evidence_docs = docs if docs is not None else _load_event_docs(session, event.event_id)
    if not evidence_docs:
        _persist_skip(
            session,
            event.event_id,
            status="skipped",
            reason="evidence_docs_unresolved",
            analysis={
                "gate_reason": reason,
                "status": "NOT_AVAILABLE",
                "open_questions": ["evidence_links_present_but_docs_missing"],
            },
        )
        return DeepAnalysisOutcome(status="skipped", reason="evidence_docs_unresolved")

    payload = _build_payload(event, evidence_docs)
    user = (
        f"## 事件\n{json.dumps(payload['event'], ensure_ascii=False)}\n\n"
        f"## 证据文档\n{json.dumps(payload['documents'], ensure_ascii=False)}\n\n"
        "请返回 JSON，字段：\n"
        "summary (string),\n"
        "chain_impact ([{segment, direction, mechanism, confidence, evidence_ids}]),\n"
        "expectation_gap ({consensus, new_info, gap_assessment, evidence_ids}),\n"
        "risk_explain ([{risk_type, severity, mechanism, evidence_ids}]),\n"
        "open_questions ([string]),\n"
        "evidence_refs ([{document_id, excerpt, role}]),\n"
        "inferences ([{claim, label: FACT|RUMOR|INFERENCE, evidence_ids}]).\n"
        "每条传导/预期差/风险结论必须引用 evidence_ids（文档 document_id）。"
        "无证据支撑的字段填 null，不得编造未提供的数字。"
    )

    try:
        from indusradar.llm.deepseek import DeepSeekClient

        client = DeepSeekClient(settings)
        result = client.generate_json(system_prompt=SYSTEM, user_prompt=user)
        analysis = dict(result.parsed)
        analysis["gate_reason"] = reason
        analysis["evidence_status"] = evidence_reason
        analysis.setdefault("open_questions", [])
        analysis = _sanitize_analysis(analysis, evidence_docs)
        refs = analysis.get("evidence_refs") or []
        row = GptAnalysisRow(
            event_id=event.event_id,
            analysis_type="deep_research",
            prompt_version=PROMPT_VERSION,
            model_name=result.model_version,
            analysis_json=json.dumps(analysis, ensure_ascii=False),
            evidence_refs=json.dumps(refs, ensure_ascii=False),
            created_at=datetime.now(timezone.utc),
            status="ok",
        )
        session.add(row)
        event.gpt_upgraded = True
        event.last_updated_at = datetime.now(timezone.utc)
        # Enrich open_questions without inventing facts
        existing_q = []
        try:
            existing_q = json.loads(event.open_questions_json or "[]")
        except json.JSONDecodeError:
            existing_q = []
        for q in analysis.get("open_questions") or []:
            if q and q not in existing_q:
                existing_q.append(q)
        event.open_questions_json = json.dumps(existing_q, ensure_ascii=False)
        session.flush()
        return DeepAnalysisOutcome(
            status="ok",
            reason=reason,
            analysis=analysis,
            model_name=result.model_version,
            row_id=row.id,
        )
    except Exception as exc:  # noqa: BLE001 — soft-fail GPT
        _persist_skip(
            session,
            event.event_id,
            status="error",
            reason=str(exc)[:400],
            analysis={"gate_reason": reason, "error": str(exc)[:400]},
        )
        return DeepAnalysisOutcome(
            status="error",
            reason=str(exc)[:400],
            errors=[str(exc)],
        )


def _sanitize_analysis(
    analysis: dict[str, Any],
    docs: list[RawDocumentRow],
) -> dict[str, Any]:
    """Drop ungrounded claims; keep only evidence_ids that match provided docs."""
    known = {d.content_hash for d in docs}
    known.update({d.content_hash[:12] for d in docs})

    def _ids_ok(ids: Any) -> list[str]:
        if not isinstance(ids, list):
            return []
        out: list[str] = []
        for i in ids:
            s = str(i)
            if s in known or any(s.startswith(h) or h.startswith(s) for h in known):
                out.append(s)
        return out

    chain = analysis.get("chain_impact") or []
    if isinstance(chain, list):
        cleaned_chain = []
        for item in chain:
            if not isinstance(item, dict):
                continue
            eids = _ids_ok(item.get("evidence_ids"))
            if not eids:
                continue
            item = dict(item)
            item["evidence_ids"] = eids
            cleaned_chain.append(item)
        analysis["chain_impact"] = cleaned_chain

    gap = analysis.get("expectation_gap")
    if isinstance(gap, dict):
        eids = _ids_ok(gap.get("evidence_ids"))
        if eids:
            gap = dict(gap)
            gap["evidence_ids"] = eids
            analysis["expectation_gap"] = gap
        else:
            analysis["expectation_gap"] = {
                "consensus": gap.get("consensus"),
                "new_info": gap.get("new_info"),
                "gap_assessment": None,
                "evidence_ids": [],
                "status": "NOT_AVAILABLE",
            }

    risks = analysis.get("risk_explain") or []
    if isinstance(risks, list):
        cleaned_risks = []
        for item in risks:
            if not isinstance(item, dict):
                continue
            eids = _ids_ok(item.get("evidence_ids"))
            if not eids:
                continue
            item = dict(item)
            item["evidence_ids"] = eids
            cleaned_risks.append(item)
        analysis["risk_explain"] = cleaned_risks

    refs = analysis.get("evidence_refs") or []
    if isinstance(refs, list):
        cleaned_refs = []
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            doc_id = str(ref.get("document_id") or "")
            if doc_id and (
                doc_id in known or any(doc_id.startswith(h) or h.startswith(doc_id) for h in known)
            ):
                cleaned_refs.append(ref)
        # Fallback: synthesize refs from provided docs when model omitted them
        if not cleaned_refs:
            cleaned_refs = [
                {
                    "document_id": d.content_hash,
                    "excerpt": (d.summary or d.title or "")[:120],
                    "role": "supporting",
                }
                for d in docs[:6]
            ]
        analysis["evidence_refs"] = cleaned_refs

    inferences = analysis.get("inferences") or []
    if isinstance(inferences, list):
        cleaned_inf = []
        for item in inferences:
            if not isinstance(item, dict):
                continue
            eids = _ids_ok(item.get("evidence_ids"))
            if not eids:
                continue
            item = dict(item)
            item["evidence_ids"] = eids
            cleaned_inf.append(item)
        analysis["inferences"] = cleaned_inf

    return analysis


def _persist_skip(
    session: Session,
    event_id: str,
    *,
    status: str,
    reason: str,
    analysis: dict[str, Any],
) -> None:
    session.add(
        GptAnalysisRow(
            event_id=event_id,
            analysis_type="deep_research",
            prompt_version=PROMPT_VERSION,
            model_name=None,
            analysis_json=json.dumps({**analysis, "skip_reason": reason}, ensure_ascii=False),
            evidence_refs="[]",
            created_at=datetime.now(timezone.utc),
            status=status,
        )
    )
    session.flush()


def _load_event_docs(session: Session, event_id: str) -> list[RawDocumentRow]:
    from sqlalchemy import select

    links = list(
        session.scalars(select(EventEvidenceRow).where(EventEvidenceRow.event_id == event_id)).all()
    )
    if not links:
        return []
    hashes = [lnk.document_id for lnk in links]
    return list(
        session.scalars(select(RawDocumentRow).where(RawDocumentRow.content_hash.in_(hashes))).all()
    )


def _build_payload(event: EventRow, docs: list[RawDocumentRow]) -> dict[str, Any]:
    return {
        "event": {
            "event_id": event.event_id,
            "title": event.title,
            "summary": event.summary,
            "event_type": event.event_type,
            "primary_topic": event.primary_topic,
            "event_status": event.event_status,
            "evidence_grade": event.evidence_grade or event.evidence_level,
            "importance_score": event.importance_score,
            "impact_direction": event.impact_direction or event.direction,
        },
        "documents": [
            {
                "document_id": d.content_hash,
                "title": d.title,
                "summary": d.summary,
                "url": d.url,
                "publisher": d.publisher,
                "source_tier": d.source_tier,
                "source_category": d.source_category,
                "published_at": d.published_at.isoformat() if d.published_at else None,
                "excerpt": (d.content or d.summary or d.title or "")[:1200],
            }
            for d in docs
        ],
    }
