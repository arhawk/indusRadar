"""Minimal human review queue for high-risk / UNKNOWN Jev outputs."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import JevReviewQueueRow
from indusradar.jev.adapter import JevCallResult
from indusradar.jev.tasks import JevTaskDefinition, JevTaskId

# High-risk tasks / labels that should not auto-trust UNKNOWN→fact pipelines.
_HIGH_RISK_TASKS = {
    JevTaskId.J02.value,
    JevTaskId.J03.value,
    JevTaskId.J06.value,
    JevTaskId.J09.value,
}


def maybe_enqueue_review(
    session: Any,
    result: JevCallResult,
    task: JevTaskDefinition,
) -> JevReviewQueueRow | None:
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
    if result.unknown_fields:
        needs = True
        reason_parts.append("unknown_fields")
    if not needs:
        return None
    row = JevReviewQueueRow(
        task_id=result.task_id,
        input_id=result.input_id,
        validation_status=result.validation_status,
        reason="; ".join(reason_parts)[:400],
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
