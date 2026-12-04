"""Human review queue for high-risk / UNKNOWN Jev outputs (architecture §12.3)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import JevReviewQueueRow
from indusradar.jev.adapter import JevCallResult
from indusradar.jev.tasks import JevTaskDefinition, JevTaskId

# High-risk tasks that should not auto-trust UNKNOWN→fact pipelines.
_HIGH_RISK_TASKS = {
    JevTaskId.J02.value,
    JevTaskId.J03.value,
    JevTaskId.J06.value,
    JevTaskId.J08.value,
    JevTaskId.J09.value,
}

# Secondary nulls kept on purpose (never invent mid-scores) — not alone a review trigger
# when the primary Score/Choice already validated ok.
_SECONDARY_UNKNOWN_FIELDS = {
    "probability_score",
    "impact_score",
    "scope_score",
    "duration_score",
    "reversibility_score",
    "dimension_scores",
}

_RESOLVE_STATUSES = {"reviewed", "dismissed"}


def maybe_enqueue_review(
    session: Any,
    result: JevCallResult,
    task: JevTaskDefinition,
    *,
    evidence_grade: str | None = None,
    importance_score: float | None = None,
) -> JevReviewQueueRow | None:
    """Enqueue when status is bad, UNKNOWN fields, or §12.3 E4/E5 + high importance."""
    if session is None:
        return None
    needs = False
    reason_parts: list[str] = []
    if result.validation_status in {"unknown", "error", "not_configured"}:
        needs = True
        reason_parts.append(f"status={result.validation_status}")
    if task.task_id in _HIGH_RISK_TASKS and result.validation_status != "ok":
        needs = True
        reason_parts.append("high_risk_task")
    primary_unknown = [
        f for f in (result.unknown_fields or []) if f not in _SECONDARY_UNKNOWN_FIELDS
    ]
    if primary_unknown:
        needs = True
        reason_parts.append("unknown_fields")
    # Architecture §12.3: E4/E5 but importance评分较高 → human review.
    grade = (evidence_grade or "").upper()
    if grade in {"E4", "E5"} and importance_score is not None and importance_score >= 7.0:
        needs = True
        reason_parts.append(f"weak_evidence_high_importance:{grade}/{importance_score}")
    if not needs:
        return None
    row = JevReviewQueueRow(
        task_id=result.task_id,
        input_id=result.input_id,
        validation_status=result.validation_status,
        reason="; ".join(dict.fromkeys(reason_parts))[:400],
        status="pending",
        created_at=datetime.now(timezone.utc),
    )
    session.add(row)
    session.flush()
    return row


def list_pending_reviews(session: Session, *, limit: int = 50) -> list[JevReviewQueueRow]:
    return list(
        session.scalars(
            select(JevReviewQueueRow)
            .where(JevReviewQueueRow.status == "pending")
            .order_by(JevReviewQueueRow.created_at.desc())
            .limit(limit)
        ).all()
    )


def list_reviews(
    session: Session,
    *,
    status: str | None = "pending",
    limit: int = 50,
) -> list[JevReviewQueueRow]:
    q = select(JevReviewQueueRow).order_by(JevReviewQueueRow.created_at.desc()).limit(limit)
    if status:
        q = (
            select(JevReviewQueueRow)
            .where(JevReviewQueueRow.status == status)
            .order_by(JevReviewQueueRow.created_at.desc())
            .limit(limit)
        )
    return list(session.scalars(q).all())


def resolve_review(
    session: Session,
    review_id: int,
    *,
    status: str = "reviewed",
) -> JevReviewQueueRow:
    """Mark a queue row reviewed or dismissed."""
    if status not in _RESOLVE_STATUSES:
        raise ValueError(f"status must be one of {sorted(_RESOLVE_STATUSES)}")
    row = session.get(JevReviewQueueRow, review_id)
    if row is None:
        raise KeyError(f"review id not found: {review_id}")
    row.status = status
    row.reviewed_at = datetime.now(timezone.utc)
    session.flush()
    return row
