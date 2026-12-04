"""Map raw TypeSafe adapter answers into per-task schema result objects."""

from __future__ import annotations

from typing import Any

from indusradar.jev.adapter import JevCallResult, JevTaskKind
from indusradar.jev.tasks import JevTaskDefinition, JevTaskId
from indusradar.jev.unknown import unknown_result_payload


def _clamp_score(
    value: Any,
    *,
    scale: tuple[float, float] | None,
) -> float | None:
    """Coerce numeric score into ``scale`` bounds; non-numeric → None (never invent)."""
    if value is None:
        return None
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    if scale is None:
        return score
    lo, hi = float(scale[0]), float(scale[1])
    if score < lo:
        return lo
    if score > hi:
        return hi
    return score


def map_adapter_result(
    task: JevTaskDefinition,
    remote: JevCallResult,
    *,
    text: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a schema-shaped ``result`` dict from adapter Choice/Score/Noul output."""
    base = unknown_result_payload(task, text=text, extra=extra)
    result = dict(base["result"])
    unknown_fields = list(base["unknown_fields"])
    conf = remote.confidence

    if remote.result is None or remote.validation_status != "ok":
        return {"result": result, "confidence": conf, "unknown_fields": unknown_fields}

    raw = remote.result if isinstance(remote.result, dict) else {}
    tid = task.task_id

    if task.kind is JevTaskKind.CHOICE:
        label = str(raw.get("label") or raw.get("choice") or "UNKNOWN")
        if tid == JevTaskId.J01.value:
            result["primary_topic"] = label
            result["classification_confidence"] = conf
            result["unknown_reason"] = None if label != "UNKNOWN" else result.get("unknown_reason")
            unknown_fields = [] if label != "UNKNOWN" else unknown_fields
        elif tid == JevTaskId.J02.value:
            result["event_type"] = label
            result["event_summary"] = (text or "")[:240] or None
            unknown_fields = [] if label != "UNKNOWN" else ["event_type"]
        elif tid == JevTaskId.J03.value:
            if label in {"E1", "E2", "E3", "E4", "E5", "UNKNOWN"}:
                result["evidence_grade"] = label
            result["classification_reason"] = f"jev_choice={label}"
            unknown_fields = [f for f in unknown_fields if f != "evidence_grade"] if label != "UNKNOWN" else unknown_fields
        elif tid == JevTaskId.J04.value:
            result["event_stage"] = label
            unknown_fields = [] if label != "UNKNOWN" else unknown_fields
        elif tid == JevTaskId.J05.value:
            result["impact_direction"] = label
            unknown_fields = [f for f in unknown_fields if f != "impact_direction"] if label != "UNKNOWN" else unknown_fields
        elif tid == JevTaskId.J07.value:
            result["risk_type"] = label
            unknown_fields = [] if label != "UNKNOWN" else unknown_fields
        elif tid == JevTaskId.J10.value:
            if label != "UNKNOWN":
                result["entities"] = [{"name": label, "entity_type": label, "ticker": None}]
                unknown_fields = []
        else:
            result["value"] = label
            unknown_fields = [] if label != "UNKNOWN" else unknown_fields

    elif task.kind is JevTaskKind.SCORE:
        score = _clamp_score(raw.get("score"), scale=task.score_scale)
        if tid == JevTaskId.J06.value:
            result["importance_score"] = score
            result["score_reason"] = "jev_score" if score is not None else result.get("score_reason")
            unknown_fields = [] if score is not None else unknown_fields
        elif tid == JevTaskId.J08.value:
            result["risk_score"] = score
            # Keep probability/impact null unless separately scored — never invent.
            result["score_reason"] = "jev_score" if score is not None else result.get("score_reason")
            unknown_fields = ["probability_score", "impact_score"] if score is not None else unknown_fields
        else:
            result["score"] = score

    elif task.kind is JevTaskKind.NOUL:
        answer = str(raw.get("answer") or "UNKNOWN")
        if tid == JevTaskId.J09.value:
            result["answer"] = answer
            unknown_fields = [] if answer != "UNKNOWN" else ["answer"]
        else:
            result["answer"] = answer

    return {"result": result, "confidence": conf, "unknown_fields": unknown_fields}
