"""Unified pipeline quality report (round-2 data quality)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import CollectionQualityRunRow, SourceHealthRow


@dataclass
class QualityReport:
    pipeline: str
    as_of: str
    sources_expected: list[str] = field(default_factory=list)
    sources_succeeded: list[str] = field(default_factory=list)
    sources_failed: list[str] = field(default_factory=list)
    documents_collected: int = 0
    documents_after_dedup: int = 0
    records_parsed: int = 0
    records_rejected: int = 0
    data_status: str = "UNKNOWN"
    # available | NOT_AVAILABLE | NOT_FOUND | PARTIAL | ERROR | UNKNOWN | UNDETERMINED
    collection_status: str = "UNKNOWN"
    # COMPLETE | PARTIAL | ERROR | UNKNOWN
    missing_reason: str | None = None
    extras: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def persist_quality_run(
    session: Session,
    report: QualityReport,
    *,
    run_id: str | None = None,
) -> None:
    """Upsert one quality row per (pipeline, as_of, run_id)."""
    rid = run_id or f"{report.pipeline}:{report.as_of}"
    existing = session.scalar(
        select(CollectionQualityRunRow).where(
            CollectionQualityRunRow.pipeline == report.pipeline,
            CollectionQualityRunRow.as_of_date == report.as_of,
            CollectionQualityRunRow.run_id == rid,
        )
    )
    payload = json.dumps(report.to_dict(), ensure_ascii=False)
    now = datetime.now(timezone.utc)
    if existing:
        existing.report_json = payload
        existing.data_status = report.data_status
        existing.collection_status = report.collection_status
        existing.missing_reason = report.missing_reason
        existing.fetched_at = now
        return
    session.add(
        CollectionQualityRunRow(
            pipeline=report.pipeline,
            as_of_date=report.as_of,
            run_id=rid,
            report_json=payload,
            data_status=report.data_status,
            collection_status=report.collection_status,
            missing_reason=report.missing_reason,
            fetched_at=now,
        )
    )


def source_health_snapshot(
    session: Session,
    expected: list[str],
) -> tuple[list[str], list[str], str]:
    """Return (succeeded, failed, collection_status) for expected source_id prefixes."""
    rows = list(session.scalars(select(SourceHealthRow)).all())
    by_id = {r.source_id: r for r in rows}
    succeeded: list[str] = []
    failed: list[str] = []
    for exp in expected:
        matches = [
            r for sid, r in by_id.items() if sid == exp or sid.startswith(exp + ":")
        ]
        if not matches:
            failed.append(exp)
            continue
        parent = by_id.get(exp)
        if parent is not None:
            (succeeded if parent.ok else failed).append(exp)
            continue
        if any(m.ok for m in matches):
            succeeded.append(exp)
        else:
            failed.append(exp)
    if not expected:
        status = "UNKNOWN"
    elif not failed:
        status = "COMPLETE"
    elif not succeeded:
        status = "ERROR"
    else:
        status = "PARTIAL"
    return succeeded, failed, status
