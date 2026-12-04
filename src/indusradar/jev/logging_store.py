"""Persist Jev call logs (master §10.6 jev_results)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from indusradar.db.models import JevResultRow
from indusradar.jev.adapter import JevCallResult


def log_jev_call(
    session: Session,
    result: JevCallResult,
    *,
    document_id: str | None = None,
    event_id: str | None = None,
    model_name: str | None = None,
    model_version: str | None = None,
    created_at: datetime | None = None,
) -> JevResultRow:
    row = JevResultRow(
        document_id=document_id,
        event_id=event_id,
        task_id=result.task_id,
        task_version=result.task_version,
        model_name=model_name,
        model_version=model_version,
        input_hash=(result.raw or {}).get("input_hash"),
        input_id=result.input_id,
        result_json=json.dumps(
            {
                "result": result.result,
                "confidence": result.confidence,
                "unknown_fields": result.unknown_fields,
                "validation_status": result.validation_status,
                "error": result.error,
                "task_kind": result.task_kind.value,
            },
            ensure_ascii=False,
        ),
        confidence=result.confidence,
        validation_status=result.validation_status,
        created_at=created_at or datetime.now(timezone.utc),
    )
    session.add(row)
    session.flush()
    return row
