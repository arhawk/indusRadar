"""Phase 4 event library: classified docs → clustered events + evidence + selective GPT.

Rules:
- Multi-doc (reprints / same body) → one event.
- Jev soft-fails without ``JEV_API_KEY`` (UNKNOWN labels / null scores).
- GPT soft-fails without ``INDUSRADAR_LLM_API_KEY``; only high E/I events upgrade.
- Never mutates raw market observations / daily metrics.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import EventEvidenceRow, EventRow, RawDocumentRow
from indusradar.gpt.deep_analysis import DeepAnalysisOutcome, run_deep_analysis, should_run_deep_analysis
from indusradar.jev.adapter import JevAdapter
from indusradar.jev.registry import run_task
from indusradar.jev.tasks import JevTaskId
from indusradar.settings import Settings, get_settings

PROMPT_VERSION = "event_library_v1"

# Classification tasks applied to the canonical document of each cluster.
_JEV_TASKS = (
    JevTaskId.J01.value,
    JevTaskId.J02.value,
    JevTaskId.J03.value,
    JevTaskId.J05.value,
    JevTaskId.J06.value,
)

# Order / optical progress stage — only when the doc looks order/validation related.
_OPTICAL_ORDER_HINTS = (
    "1.6t",
    "1.6 t",
    "800g",
    "光模块",
    "optical",
    "订单",
    "客户验证",
    "送样",
    "量产",
    "cpo",
)


@dataclass
class EventBuildResult:
    events_created: int = 0
    events_updated: int = 0
    evidence_links: int = 0
    clusters: int = 0
    gpt_ok: int = 0
    gpt_skipped: int = 0
    gpt_not_configured: int = 0
    gpt_error: int = 0
    jev_not_configured: bool = False
    event_ids: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def build_events_from_documents(
    session: Session,
    trade_date: date,
    *,
    settings: Settings | None = None,
    lookback_days: int = 3,
    max_docs: int = 80,
    run_gpt: bool = True,
) -> EventBuildResult:
    """Cluster recent raw_documents into events, link evidence, optionally GPT-upgrade."""
    settings = settings or get_settings()
    result = EventBuildResult()
    start = trade_date - timedelta(days=lookback_days)
    docs = list(
        session.scalars(
            select(RawDocumentRow)
            .where(
                RawDocumentRow.is_mock.is_(False),
                RawDocumentRow.fetched_at
                >= datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc),
            )
            .order_by(RawDocumentRow.fetched_at.desc())
            .limit(max_docs)
        ).all()
    )
    if not docs:
        result.notes.append("no_documents")
        return result

    clusters = cluster_documents(docs)
    result.clusters = len(clusters)
    adapter = JevAdapter(settings)
    result.jev_not_configured = not adapter.configured
    now = datetime.now(timezone.utc)

    for cluster_key, members in clusters.items():
        canon = _canonical_doc(members)
        text = _doc_text(canon)
        jev = _classify_document(
            session,
            adapter=adapter,
            settings=settings,
            doc=canon,
            text=text,
        )
        event_id = _event_id_for(cluster_key)
        existing = session.scalar(select(EventRow).where(EventRow.event_id == event_id))
        row = _upsert_event_row(
            session,
            existing=existing,
            event_id=event_id,
            cluster_key=cluster_key,
            canon=canon,
            members=members,
            jev=jev,
            now=now,
        )
        if existing is None:
            result.events_created += 1
        else:
            result.events_updated += 1
        result.event_ids.append(event_id)

        for doc in members:
            role = "primary" if doc.content_hash == canon.content_hash else "supporting"
            relationship = "original"
            if doc.reprint_of_hash:
                role = "reprint"
                relationship = "reprint"
            elif doc.body_hash and canon.body_hash and doc.body_hash == canon.body_hash and doc is not canon:
                relationship = "same_body"
            linked = _upsert_evidence(
                session,
                event_id=event_id,
                doc=doc,
                role=role,
                relationship=relationship,
                evidence_grade=row.evidence_grade,
                now=now,
            )
            if linked:
                result.evidence_links += 1

        if run_gpt:
            outcome = run_deep_analysis(session, row, docs=members, settings=settings)
            _tally_gpt(result, outcome)

    session.flush()
    return result


def cluster_documents(docs: list[RawDocumentRow]) -> dict[str, list[RawDocumentRow]]:
    """Group documents: shared body_hash / reprint chain → one cluster; else title fingerprint."""
    by_body: dict[str, list[RawDocumentRow]] = {}
    orphans: list[RawDocumentRow] = []

    # Resolve reprint_of_hash → body of canonical when possible
    hash_to_doc = {d.content_hash: d for d in docs}
    for doc in docs:
        body = doc.body_hash
        if not body and doc.reprint_of_hash:
            parent = hash_to_doc.get(doc.reprint_of_hash)
            if parent and parent.body_hash:
                body = parent.body_hash
            else:
                body = f"reprint:{doc.reprint_of_hash}"
        if body:
            by_body.setdefault(f"body:{body}", []).append(doc)
        else:
            orphans.append(doc)

    # Title fingerprint clusters for orphans
    by_title: dict[str, list[RawDocumentRow]] = {}
    for doc in orphans:
        fp = title_fingerprint(doc.title)
        by_title.setdefault(f"title:{fp}", []).append(doc)

    clusters = {**by_body, **by_title}
    return clusters


def title_fingerprint(title: str) -> str:
    """Normalize title for weak clustering when body_hash is missing."""
    text = (title or "").lower()
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[^\w\u4e00-\u9fff]+", "", text)
    text = text.strip()[:80] or "untitled"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _canonical_doc(members: list[RawDocumentRow]) -> RawDocumentRow:
    """Prefer earliest non-reprint, then earliest published/fetched."""
    originals = [d for d in members if not d.reprint_of_hash]
    pool = originals or members

    def sort_key(d: RawDocumentRow) -> tuple:
        pub = d.published_at or d.fetched_at
        # Prefer higher-tier sources as primary
        tier_rank = {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4}.get((d.source_tier or "C").upper(), 2)
        return (tier_rank, pub)

    return sorted(pool, key=sort_key)[0]


def _doc_text(doc: RawDocumentRow) -> str:
    parts = [doc.title or "", doc.summary or "", (doc.content or "")[:4000]]
    return "\n\n".join(p for p in parts if p).strip()


def _classify_document(
    session: Session,
    *,
    adapter: JevAdapter,
    settings: Settings,
    doc: RawDocumentRow,
    text: str,
) -> dict[str, Any]:
    """Run J01/J02/J03/J05/J06 (+ J04 for optical/order docs); soft-fail → UNKNOWN / null."""
    out: dict[str, Any] = {}
    tasks = list(_JEV_TASKS)
    low = (text or "").lower()
    if any(h in low for h in _OPTICAL_ORDER_HINTS):
        tasks.append(JevTaskId.J04.value)
    for task_id in tasks:
        try:
            call = run_task(
                task_id,
                input_id=doc.content_hash,
                text=text,
                adapter=adapter,
                settings=settings,
                document_id=doc.content_hash,
                session=session,
            )
            out[task_id] = {
                "status": call.validation_status,
                "result": call.result,
                "confidence": call.confidence,
                "unknown_fields": call.unknown_fields,
                "error": call.error,
            }
        except Exception as exc:  # noqa: BLE001
            out[task_id] = {"status": "error", "result": None, "error": str(exc)[:300]}
    return out


def _pick(jev: dict[str, Any], task_id: str, field: str, default: Any = None) -> Any:
    block = jev.get(task_id) or {}
    result = block.get("result") or {}
    if isinstance(result, dict):
        return result.get(field, default)
    return default


def _upsert_event_row(
    session: Session,
    *,
    existing: EventRow | None,
    event_id: str,
    cluster_key: str,
    canon: RawDocumentRow,
    members: list[RawDocumentRow],
    jev: dict[str, Any],
    now: datetime,
) -> EventRow:
    primary_topic = _pick(jev, JevTaskId.J01.value, "primary_topic", "UNKNOWN")
    event_type = _pick(jev, JevTaskId.J02.value, "event_type", "UNKNOWN")
    evidence_grade = _pick(jev, JevTaskId.J03.value, "evidence_grade", "UNKNOWN")
    event_status = _pick(jev, JevTaskId.J03.value, "event_status", "UNKNOWN")
    completeness = _pick(jev, JevTaskId.J03.value, "evidence_completeness", "UNKNOWN")
    impact_direction = _pick(jev, JevTaskId.J05.value, "impact_direction", "UNKNOWN")
    time_horizon = _pick(jev, JevTaskId.J05.value, "time_horizon", "UNKNOWN")
    importance = _pick(jev, JevTaskId.J06.value, "importance_score", None)
    if importance is not None:
        try:
            importance = float(importance)
        except (TypeError, ValueError):
            importance = None

    # Independent source count heuristic from cluster size (reprints don't inflate).
    independent = len({(d.body_hash or d.content_hash) for d in members if not d.reprint_of_hash}) or 1
    if independent >= 2 and event_status in {None, "UNKNOWN", "REPORTED"}:
        # Soft signal only — do not invent CONFIRMED; CONFLICTED only if Jev said so.
        pass
    if independent >= 2 and evidence_grade in {"E4", "E5", "UNKNOWN"}:
        # Multi independent weak sources stay as-is; completeness bump is informational.
        if completeness in {None, "UNKNOWN", "C0", "C1"}:
            completeness = "C2"

    summary = (_pick(jev, JevTaskId.J02.value, "event_summary") or canon.summary or canon.title or "")[
        :2000
    ]
    topics = [primary_topic] if primary_topic and primary_topic != "UNKNOWN" else []
    entities: list[str] = []

    # Legacy A–E evidence_level for older report paths (map E1→A … E5→E).
    legacy_level = {"E1": "A", "E2": "B", "E3": "C", "E4": "D", "E5": "E"}.get(
        str(evidence_grade).upper(), "D"
    )
    direction = {
        "STRONG_POSITIVE": "positive",
        "POSITIVE": "positive",
        "NEGATIVE": "negative",
        "STRONG_NEGATIVE": "negative",
        "NEUTRAL": "neutral",
        "MIXED": "mixed",
    }.get(str(impact_direction).upper(), "uncertain")
    horizon = {
        "IMMEDIATE": "immediate",
        "SHORT": "short_term",
        "SHORT_TERM": "short_term",
        "MEDIUM": "medium_term",
        "MEDIUM_TERM": "medium_term",
        "LONG": "long_term",
        "LONG_TERM": "long_term",
    }.get(str(time_horizon).upper(), "unknown")

    impact_level = None
    if importance is not None:
        if importance >= 9:
            impact_level = "I5"
        elif importance >= 7:
            impact_level = "I4"
        elif importance >= 5:
            impact_level = "I3"
        elif importance >= 3:
            impact_level = "I2"
        else:
            impact_level = "I1"

    evidence_payload = [
        {
            "document_id": d.content_hash,
            "url": d.url,
            "source_id": d.source_id,
            "title": d.title,
            "role": "primary" if d.content_hash == canon.content_hash else "supporting",
        }
        for d in members
    ]

    upgrade, gate_reason = should_run_deep_analysis(
        evidence_grade=str(evidence_grade) if evidence_grade else None,
        importance_score=importance,
        event_status=str(event_status) if event_status else None,
    )

    payload = {
        "title": (canon.title or "未命名事件")[:512],
        "summary": summary or (canon.title or ""),
        "event_date": canon.published_at,
        "topics_json": json.dumps(topics, ensure_ascii=False),
        "entities_json": json.dumps(entities, ensure_ascii=False),
        "direction": direction,
        "impact_horizon": horizon,
        "evidence_level": legacy_level,
        "evidence_json": json.dumps(evidence_payload, ensure_ascii=False),
        "open_questions_json": json.dumps(
            [] if evidence_grade not in {None, "UNKNOWN", "E5"} else ["evidence_insufficient"],
            ensure_ascii=False,
        ),
        "model_name": "jev+event_library",
        "prompt_version": PROMPT_VERSION,
        "quality_flags_json": json.dumps(
            [gate_reason] + (["gpt_candidate"] if upgrade else ["archive_or_jev_only"]),
            ensure_ascii=False,
        ),
        "event_type": str(event_type) if event_type else None,
        "primary_topic": str(primary_topic) if primary_topic else None,
        "event_status": str(event_status) if event_status else None,
        "evidence_grade": str(evidence_grade) if evidence_grade else None,
        "evidence_completeness": str(completeness) if completeness else None,
        "impact_level": impact_level,
        "impact_direction": str(impact_direction) if impact_direction else None,
        "importance_score": importance,
        "last_updated_at": now,
        "cluster_key": cluster_key,
        "jev_summary_json": json.dumps(jev, ensure_ascii=False),
    }

    if existing:
        for k, v in payload.items():
            setattr(existing, k, v)
        if existing.first_seen_at is None:
            existing.first_seen_at = canon.published_at or canon.fetched_at or now
        return existing

    row = EventRow(
        event_id=event_id,
        created_at=now,
        first_seen_at=canon.published_at or canon.fetched_at or now,
        gpt_upgraded=False,
        **payload,
    )
    session.add(row)
    return row


def _upsert_evidence(
    session: Session,
    *,
    event_id: str,
    doc: RawDocumentRow,
    role: str,
    relationship: str,
    evidence_grade: str | None,
    now: datetime,
) -> bool:
    existing = session.scalar(
        select(EventEvidenceRow).where(
            EventEvidenceRow.event_id == event_id,
            EventEvidenceRow.document_id == doc.content_hash,
            EventEvidenceRow.evidence_role == role,
        )
    )
    excerpt = (doc.summary or doc.title or "")[:500]
    if existing:
        existing.evidence_grade = evidence_grade
        existing.evidence_excerpt = excerpt
        existing.source_relationship = relationship
        return False
    session.add(
        EventEvidenceRow(
            event_id=event_id,
            document_id=doc.content_hash,
            evidence_role=role,
            evidence_grade=evidence_grade,
            evidence_excerpt=excerpt,
            source_relationship=relationship,
            created_at=now,
        )
    )
    return True


def _event_id_for(cluster_key: str) -> str:
    digest = hashlib.sha256(cluster_key.encode("utf-8")).hexdigest()[:12]
    return f"EVT-{digest}"


def _tally_gpt(result: EventBuildResult, outcome: DeepAnalysisOutcome) -> None:
    if outcome.status == "ok":
        result.gpt_ok += 1
    elif outcome.status == "skipped":
        result.gpt_skipped += 1
    elif outcome.status == "not_configured":
        result.gpt_not_configured += 1
    else:
        result.gpt_error += 1
