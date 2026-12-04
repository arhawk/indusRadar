"""Build schema-valid UNKNOWN payloads — never invent labels or mid-scores."""

from __future__ import annotations

from typing import Any

from indusradar.jev.tasks import JevTaskDefinition, JevTaskId


def unknown_result_payload(
    task: JevTaskDefinition,
    *,
    text: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return UNKNOWN-heavy result when evidence is insufficient or model unavailable.

    Numeric scores stay ``null`` (missing ≠ 0 / mid-score).
    """
    reason = "insufficient_evidence_or_model_unavailable"
    if not (text or "").strip():
        reason = "empty_input"

    tid = task.task_id
    if tid == JevTaskId.J01.value:
        result: dict[str, Any] = {
            "primary_topic": "UNKNOWN",
            "secondary_topics": [],
            "classification_confidence": None,
            "evidence_spans": [],
            "unknown_reason": reason,
        }
        unknown_fields = ["primary_topic", "classification_confidence"]
    elif tid == JevTaskId.J02.value:
        result = {
            "event_type": "UNKNOWN",
            "secondary_event_types": [],
            "event_summary": None,
            "evidence_spans": [],
            "unknown_reason": reason,
        }
        unknown_fields = ["event_type", "event_summary"]
    elif tid == JevTaskId.J03.value:
        result = {
            "evidence_grade": "UNKNOWN",
            "event_status": "UNKNOWN",
            "evidence_completeness": "UNKNOWN",
            "source_type": None,
            "direct_evidence": "UNKNOWN",
            "independent_source_count": None,
            "classification_reason": reason,
            "evidence_spans": [],
        }
        unknown_fields = [
            "evidence_grade",
            "event_status",
            "evidence_completeness",
            "direct_evidence",
            "independent_source_count",
        ]
    elif tid == JevTaskId.J04.value:
        result = {"event_stage": "UNKNOWN", "unknown_reason": reason, "evidence_spans": []}
        unknown_fields = ["event_stage"]
    elif tid == JevTaskId.J05.value:
        result = {
            "target_company": None,
            "industry_segment": None,
            "impact_direction": "UNKNOWN",
            "impact_reason": reason,
            "time_horizon": "UNKNOWN",
            "direct_or_indirect": "UNKNOWN",
            "evidence_spans": [],
        }
        unknown_fields = ["impact_direction", "time_horizon", "direct_or_indirect"]
    elif tid == JevTaskId.J06.value:
        result = {
            "importance_score": None,
            "dimension_scores": {
                "industry_scope": None,
                "supply_demand": None,
                "company_ops": None,
                "trend": None,
                "timeliness": None,
            },
            "score_reason": reason,
            "evidence_refs": [],
        }
        unknown_fields = ["importance_score", "dimension_scores"]
    elif tid == JevTaskId.J07.value:
        result = {
            "risk_type": "UNKNOWN",
            "affected_entities": [],
            "affected_segments": [],
            "risk_direction": "UNKNOWN",
            "evidence_grade": "UNKNOWN",
            "event_status": "UNKNOWN",
            "unknown_reason": reason,
        }
        unknown_fields = ["risk_type", "risk_direction"]
    elif tid == JevTaskId.J08.value:
        result = {
            "risk_score": None,
            "probability_score": None,
            "impact_score": None,
            "scope_score": None,
            "duration_score": None,
            "reversibility_score": None,
            "score_reason": reason,
        }
        unknown_fields = ["risk_score", "probability_score", "impact_score"]
    elif tid == JevTaskId.J09.value:
        question = "direct_evidence"
        if extra and extra.get("evidence_question"):
            question = str(extra["evidence_question"])
        result = {
            "answer": "UNKNOWN",
            "evidence_question": question,
            "unknown_reason": reason,
            "evidence_spans": [],
        }
        unknown_fields = ["answer"]
    elif tid == JevTaskId.J10.value:
        result = {"entities": [], "unknown_reason": reason}
        unknown_fields = ["entities"]
    else:
        result = {"value": "UNKNOWN", "unknown_reason": reason}
        unknown_fields = ["value"]

    return {"result": result, "confidence": None, "unknown_fields": unknown_fields}
