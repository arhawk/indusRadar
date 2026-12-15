"""砍单/延期 windows — NOT_FOUND only when collection_run is COMPLETE."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import (
    DocumentLinkRow,
    EventEvidenceRow,
    EventRow,
    RawDocumentRow,
    SourceHealthRow,
)
from indusradar.event_library import title_fingerprint
from indusradar.optical_metrics.config import load_optical_metrics_config
from indusradar.optical_metrics.quality import (
    QualityReport,
    persist_quality_run,
    source_health_snapshot,
)

_POLICY_DOC_PREFIXES = (
    "rss",
    "cninfo",
    "sec_edgar",
    "company_ir",
    "official_policy",
    "federal_register",
    "bis_",
    "miit_",
)

VERIFY_SINGLE = "SINGLE_SOURCE"
VERIFY_MULTI = "MULTI_SOURCE_CORROBORATED"
VERIFY_OFFICIAL = "OFFICIAL_CONFIRMED"
VERIFY_CONFLICT = "SOURCE_CONFLICT"


def _source_detail(session: Session, expected: list[str]) -> dict[str, Any]:
    """Per expected source: ok / item_count / checked_at from source_health parents."""
    rows = list(session.scalars(select(SourceHealthRow)).all())
    by_id = {r.source_id: r for r in rows}
    detail: dict[str, Any] = {}
    latest_checked: datetime | None = None
    for exp in expected:
        parent = by_id.get(exp)
        children = [
            r for sid, r in by_id.items() if sid == exp or sid.startswith(exp + ":")
        ]
        if parent is not None:
            ok = bool(parent.ok)
            item_count = int(parent.item_count or 0)
            checked = parent.checked_at
        elif children:
            ok = any(c.ok for c in children)
            item_count = sum(int(c.item_count or 0) for c in children)
            checked = max((c.checked_at for c in children if c.checked_at), default=None)
        else:
            ok = False
            item_count = 0
            checked = None
        detail[exp] = {
            "ok": ok,
            "item_count": item_count,
            "checked_at": checked.isoformat() if checked else None,
        }
        if checked is not None and (latest_checked is None or checked > latest_checked):
            latest_checked = checked
    return {
        "sources": detail,
        "sources_checked_at": latest_checked.isoformat() if latest_checked else None,
    }


def _doc_relevant(source_id: str | None) -> bool:
    sid = (source_id or "").lower()
    return any(sid == p or sid.startswith(p.rstrip("_")) or sid.startswith(p) for p in _POLICY_DOC_PREFIXES)


def _cluster_key_for_event(e: EventRow) -> str:
    if e.cluster_key:
        return e.cluster_key
    return f"title:{title_fingerprint(e.title or '')}"


def _verification_for_events(
    session: Session,
    events: list[EventRow],
) -> dict[str, Any]:
    """Cross-source verification using EventEvidence + reprint graph."""
    if not events:
        return {
            "clusters": [],
            "independent_source_n": 0,
            "verification_status": None,
        }

    event_ids = [e.event_id for e in events]
    evidence = list(
        session.scalars(
            select(EventEvidenceRow).where(EventEvidenceRow.event_id.in_(event_ids))
        ).all()
    )
    doc_ids = {ev.document_id for ev in evidence if ev.document_id}
    docs = []
    if doc_ids:
        docs = list(
            session.scalars(
                select(RawDocumentRow).where(RawDocumentRow.content_hash.in_(doc_ids))
            ).all()
        )
    docs_by_hash = {d.content_hash: d for d in docs}
    reprint_targets: set[str] = set()
    if doc_ids:
        links = list(
            session.scalars(
                select(DocumentLinkRow).where(
                    DocumentLinkRow.from_content_hash.in_(doc_ids),
                    DocumentLinkRow.relation.in_(["reprint_of", "same_body"]),
                )
            ).all()
        )
        for link in links:
            reprint_targets.add(link.from_content_hash)

    # Independent publishers: non-reprint docs; fall back to event source hints in evidence_json.
    independent_publishers: set[str] = set()
    has_conflict = False
    has_official = False
    for ev in evidence:
        if (ev.evidence_role or "").lower() == "conflicting":
            has_conflict = True
        if (ev.source_relationship or "").lower() in {"reprint", "same_body"}:
            continue
        if ev.document_id in reprint_targets:
            continue
        doc = docs_by_hash.get(ev.document_id)
        if doc is not None:
            if doc.reprint_of_hash:
                continue
            pub = (doc.publisher or doc.source_id or doc.content_hash or "").strip()
            if pub:
                independent_publishers.add(pub.lower())
            tier = (doc.source_tier or "").upper()
            cat = (doc.source_category or "").lower()
            if tier in {"A", "B"} or cat in {"official", "regulator", "exchange", "company_ir"}:
                has_official = True
        else:
            independent_publishers.add(ev.document_id)

    for e in events:
        if (e.event_status or "").upper() in {"CONFLICTED", "CONTRADICTED"}:
            has_conflict = True
        if (e.evidence_grade or e.evidence_level or "").upper() in {"E1", "A"}:
            has_official = True
        if (e.event_status or "").upper() in {"CONFIRMED", "OFFICIAL"}:
            has_official = True

    # No evidence rows: treat each event as one weak source via cluster membership.
    if not evidence:
        independent_publishers = {e.event_id for e in events}

    n_indep = len(independent_publishers)
    if has_conflict:
        status = VERIFY_CONFLICT
    elif has_official and n_indep >= 1:
        status = VERIFY_OFFICIAL
    elif n_indep >= 2:
        status = VERIFY_MULTI
    else:
        status = VERIFY_SINGLE

    return {
        "independent_source_n": n_indep,
        "verification_status": status,
        "has_conflict": has_conflict,
        "has_official": has_official,
        "event_ids": event_ids,
    }


def cut_order_window_slot(
    session: Session,
    *,
    as_of: date,
    collect_incomplete: bool | None = None,
) -> dict[str, Any]:
    """24h / 7d / 30d cut/delay stats with collection_run quality gate."""
    cfg = load_optical_metrics_config()
    types = {t.upper() for t in cfg.cut_order.event_types}
    keywords = [k.lower() for k in cfg.cut_order.keywords]
    expected = list(cfg.cut_order.expected_sources)
    succeeded, failed, coll_status = source_health_snapshot(session, expected)
    if collect_incomplete is True:
        # Explicit override from caller: treat as incomplete monitoring.
        coll_status = "ERROR" if not succeeded else "PARTIAL"
    elif collect_incomplete is False:
        coll_status = "COMPLETE"

    source_meta = _source_detail(session, expected)
    collection_run = {
        "as_of": as_of.isoformat(),
        "sources_expected": expected,
        "sources_succeeded": succeeded,
        "sources_failed": failed,
        "collection_status": coll_status,
        "keywords": list(cfg.cut_order.keywords),
        "windows_hours": list(cfg.cut_order.windows_hours),
        "sources_checked_at": source_meta["sources_checked_at"],
        "sources": source_meta["sources"],
    }

    now = datetime.combine(as_of, datetime.max.time(), tzinfo=timezone.utc)
    events = list(session.scalars(select(EventRow)).all())
    seen_ids: set[str] = set()
    windows: dict[str, dict[str, Any]] = {}
    for hours in cfg.cut_order.windows_hours:
        start = now - timedelta(hours=hours)
        label = {24: "24h", 168: "7d", 720: "30d"}.get(hours, f"{hours}h")
        matched = []
        for e in events:
            et = (e.event_type or "").upper()
            blob = f"{e.title} {e.summary}".lower()
            if et not in types and not any(k in blob for k in keywords):
                continue
            ts = e.last_updated_at or e.first_seen_at or e.created_at or e.event_date
            if ts is None:
                continue
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            if ts < start or ts > now:
                continue
            # Dedupe by event_id within window list
            if e.event_id in {m.event_id for m in matched}:
                continue
            matched.append(e)
            seen_ids.add(e.event_id)
        status_changes = sum(
            1
            for e in matched
            if (e.event_status or "").upper()
            in {"CONFIRMED", "UPDATED", "ESCALATED", "RESOLVED"}
        )
        # Cluster + verification within this window
        clusters: dict[str, list[EventRow]] = {}
        for e in matched:
            clusters.setdefault(_cluster_key_for_event(e), []).append(e)
        cluster_payloads = []
        indep_total = 0
        for ck, members in clusters.items():
            ver = _verification_for_events(session, members)
            indep_total += int(ver["independent_source_n"] or 0)
            cluster_payloads.append(
                {
                    "cluster_key": ck,
                    "event_ids": [m.event_id for m in members],
                    "titles": [(m.title or "")[:100] for m in members[:3]],
                    **ver,
                }
            )
        # Prefer worst/strongest verification across clusters for the window summary.
        window_status = VERIFY_SINGLE
        if any(c["verification_status"] == VERIFY_CONFLICT for c in cluster_payloads):
            window_status = VERIFY_CONFLICT
        elif any(c["verification_status"] == VERIFY_OFFICIAL for c in cluster_payloads):
            window_status = VERIFY_OFFICIAL
        elif any(c["verification_status"] == VERIFY_MULTI for c in cluster_payloads):
            window_status = VERIFY_MULTI
        elif not cluster_payloads:
            window_status = None

        windows[label] = {
            "new_events": len(matched),
            "status_changes": status_changes,
            "titles": [(e.title or "")[:100] for e in matched[:5]],
            "event_ids": [e.event_id for e in matched[:10]],
            "clusters": cluster_payloads[:20],
            "independent_source_n": indep_total,
            "verification_status": window_status,
        }

    # Official/news docs in the longest window — keyword hits (deduped vs events).
    max_hours = max(cfg.cut_order.windows_hours) if cfg.cut_order.windows_hours else 720
    doc_start = now - timedelta(hours=max_hours)
    docs = list(
        session.scalars(
            select(RawDocumentRow).where(RawDocumentRow.is_mock.is_(False)).limit(2000)
        ).all()
    )
    document_hits: list[dict[str, Any]] = []
    event_title_blobs = {
        f"{(e.title or '')} {(e.summary or '')}".lower()[:120] for e in events if e.event_id in seen_ids
    }
    for d in docs:
        if not _doc_relevant(d.source_id):
            continue
        ts = d.published_at or d.fetched_at
        if ts is None:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if ts < doc_start or ts > now:
            continue
        blob = f"{d.title or ''} {d.summary or ''} {d.content or ''}".lower()
        hit_kw = [k for k in keywords if k in blob]
        if not hit_kw:
            continue
        title_key = (d.title or "").lower()[:120]
        if title_key and any(title_key in eb or eb in title_key for eb in event_title_blobs if eb):
            continue
        document_hits.append(
            {
                "document_id": d.content_hash or "",
                "title": (d.title or "")[:160],
                "source_id": d.source_id,
                "url": d.url,
                "matched_keywords": hit_kw[:6],
                "is_reprint": bool(d.reprint_of_hash),
            }
        )

    # Longest-window overall verification (prefer 30d if present).
    primary_window = windows.get("30d") or next(iter(windows.values()), {})
    overall_verify = primary_window.get("verification_status")
    overall_indep = int(primary_window.get("independent_source_n") or 0)

    total_new = sum(int(w["new_events"]) for w in windows.values())
    collection_run["events_matched_dedup"] = len(seen_ids)
    collection_run["document_hits_n"] = len(document_hits)
    collection_run["independent_source_n"] = overall_indep
    collection_run["verification_status"] = overall_verify
    has_evidence = total_new > 0 or len(document_hits) > 0

    if coll_status == "ERROR":
        data_status = "NOT_AVAILABLE"
        evidence_status = "UNKNOWN"
        display = (
            f"砍单/延期监测采集失败（collection=ERROR）：预定源全部失败 "
            f"failed={failed}。窗口计数仅供参考且不得视为无事件。"
        )
        missing = "预定数据源全部失败"
    elif coll_status == "PARTIAL":
        data_status = cfg.cut_order.incomplete_status  # PARTIAL
        evidence_status = "UNKNOWN"
        display = (
            f"采集未完成（collection=PARTIAL）："
            f"24h={windows.get('24h', {}).get('new_events', 0)}，"
            f"7d={windows.get('7d', {}).get('new_events', 0)}，"
            f"30d={windows.get('30d', {}).get('new_events', 0)}；"
            f"doc_hits={len(document_hits)}；failed={failed}。"
            f"不得输出 evidence=NOT_FOUND / 确认无砍单。"
        )
        missing = f"部分源失败: {failed}"
    elif total_new > 0:
        data_status = "AVAILABLE"
        evidence_status = "AVAILABLE"
        lines = [
            f"{k}: 新增{v['new_events']} / 状态变{v['status_changes']}"
            f" / 独立源{v.get('independent_source_n', 0)} / {v.get('verification_status')}"
            for k, v in windows.items()
        ]
        display = (
            "；".join(lines)
            + " — "
            + " | ".join(t for w in windows.values() for t in w["titles"])[:240]
        )
        if document_hits:
            display += f"；文档层线索 {len(document_hits)} 条（与事件分列）"
        missing = None
    elif document_hits:
        data_status = "NOT_AVAILABLE"
        evidence_status = "UNKNOWN"
        display = (
            f"文档层线索 {len(document_hits)} 条（无结构化砍单/延期事件；"
            f"文档命中≠事件成立）— "
            + "；".join(h["title"] for h in document_hits[:4])
        )
        missing = "仅有文档层关键词线索，无结构化 CUT_ORDER/DELAY 事件"
    else:
        # COMPLETE only path may say evidence NOT_FOUND
        data_status = "NOT_AVAILABLE"
        evidence_status = "NOT_FOUND"
        display = (
            "监测流程完整（COMPLETE）且 24h/7d/30d 无匹配公开砍单/延期事件"
            "（evidence=NOT_FOUND ≠ 确认产业无砍单风险）"
        )
        missing = "完整采集后关键词/类型未命中"

    collection_run["evidence_status"] = evidence_status
    report = QualityReport(
        pipeline="cut_order",
        as_of=as_of.isoformat(),
        sources_expected=expected,
        sources_succeeded=succeeded,
        sources_failed=failed,
        documents_collected=len(events) + len(document_hits),
        documents_after_dedup=len(seen_ids) + len(document_hits),
        records_parsed=total_new,
        records_rejected=0,
        data_status=data_status,
        collection_status=coll_status,
        missing_reason=missing,
        extras={
            "collection_run": collection_run,
            "windows": windows,
            "document_hits": document_hits[:20],
            "evidence_status": evidence_status,
            "verification_status": overall_verify,
            "independent_source_n": overall_indep,
            "status_legend": {
                "collection_status": "源是否采到",
                "evidence_status": "结构化事件证据是否成立",
                "data_status": "正式结论区是否可用",
                "verification_status": (
                    "SINGLE_SOURCE|MULTI_SOURCE_CORROBORATED|"
                    "OFFICIAL_CONFIRMED|SOURCE_CONFLICT"
                ),
            },
        },
    )
    persist_quality_run(session, report)
    return {
        "status": data_status,
        "data_status": data_status,
        "collection_status": coll_status,
        "evidence_status": evidence_status,
        "verification_status": overall_verify,
        "independent_source_n": overall_indep,
        "display": display,
        "windows": windows,
        "document_hits": document_hits[:20],
        "has_new_evidence": total_new > 0,
        "has_document_context": len(document_hits) > 0,
        "collection_run": collection_run,
        "collect_incomplete": coll_status != "COMPLETE",
        "quality": report.to_dict(),
        "note": (
            "仅 COMPLETE 时允许 evidence=NOT_FOUND；"
            "转载不计入独立来源；文档层与结构化事件分列；比例永不编造"
        ),
    }
