"""1.6T / optical order & customer-validation evidence with quality statuses."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import EventRow, RawDocumentRow
from indusradar.optical_metrics.config import load_optical_metrics_config
from indusradar.optical_metrics.quality import (
    QualityReport,
    persist_quality_run,
    source_health_snapshot,
)

_AMOUNT_RE = re.compile(
    r"(?:订单金额|合同金额|order\s+(?:value|amount)|worth)\s*[约]?"
    r"[：:\s]*[\$￥¥]?\s*([\d,.]+)\s*(亿美元|百万美元|亿元|万元|USD|美元|billion|million)?",
    re.IGNORECASE,
)
# True 1.6T / 1600G optical rates — not "$1.6 trillion".
_16T_RE = re.compile(r"(?<![\d.])1\.6\s*[Tt]\b(?!\s*rillion)")
_1600G_RE = re.compile(r"\b1600\s*[Gg]\b")
# Short English names that are common substrings (meta-optics, etc.).
_BOUNDARY_COMPANIES = {"meta", "aws"}
_DOC_SOURCE_PREFIXES = ("rss", "cninfo", "company_ir", "sec_edgar")


def _grade_bucket(grade: str | None, status: str | None) -> str:
    g = (grade or "").upper()
    s = (status or "").upper()
    if g in {"E1", "A"} or s in {"CONFIRMED", "OFFICIAL"}:
        return "confirmed"
    if g in {"E2", "B", "C"} or s in {"REPORTED", "MEDIA"}:
        return "media"
    return "rumor"


def _term_in_blob(blob: str, term: str) -> bool:
    t = term.lower().strip()
    if not t:
        return False
    if t in {"1.6t", "1.6 t"}:
        return bool(_16T_RE.search(blob))
    if t == "1600g":
        return bool(_1600G_RE.search(blob))
    if t in _BOUNDARY_COMPANIES:
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9\-])", blob))
    return t in blob


def _match_event(blob: str, cfg) -> tuple[bool, list[str]]:
    """Combo retrieval: product-route + stage, or 1.6T keyword, optionally with company."""
    hits: list[str] = []
    product = [k for k in cfg.product_route_keywords if _term_in_blob(blob, k)]
    stage = [k for k in cfg.stage_keywords if _term_in_blob(blob, k)]
    company = [k for k in cfg.company_keywords if _term_in_blob(blob, k)]
    legacy_16t: list[str] = []
    if _16T_RE.search(blob):
        legacy_16t.append("1.6T")
    if _1600G_RE.search(blob):
        legacy_16t.append("1600G")
    if legacy_16t:
        hits.extend(legacy_16t)
        if company:
            hits.extend(company[:1])
        return True, hits
    if product and stage:
        hits.extend(product[:2] + stage[:2])
        if company:
            hits.extend(company[:1])
        return True, hits
    # Vendor/customer × 1.6T-ish product route (even without explicit stage token).
    strong_16t = bool(legacy_16t) or any(
        k.lower() in {"1.6t", "1.6 t", "1600g"} for k in product
    )
    if company and product and strong_16t:
        hits.extend(company[:1] + product[:2])
        return True, hits
    if company and stage and product:
        hits.extend(company[:1] + product[:1] + stage[:1])
        return True, hits
    return False, []


def _doc_in_corpus(source_id: str | None) -> bool:
    sid = (source_id or "").lower()
    if any(sid == p or sid.startswith(p + ":") or sid.startswith(p) for p in _DOC_SOURCE_PREFIXES):
        return True
    # Per-feed RSS children often keep bare ids like eetimes_rss.
    return "rss" in sid


def orders_1p6t_slot(
    session: Session,
    *,
    as_of: date,
    lookback_days: int | None = None,
) -> dict[str, Any]:
    cfg = load_optical_metrics_config()
    lb = lookback_days if lookback_days is not None else cfg.orders_1p6t.lookback_days
    types = {t.upper() for t in cfg.orders_1p6t.event_types}
    topics = {t.lower() for t in cfg.orders_1p6t.topics}
    start = datetime.combine(
        as_of - timedelta(days=lb), datetime.min.time(), tzinfo=timezone.utc
    )
    end = datetime.combine(as_of, datetime.max.time(), tzinfo=timezone.utc)
    succeeded, failed, coll_status = source_health_snapshot(
        session, list(cfg.orders_1p6t.expected_sources)
    )

    # Scan raw docs in window (rss / cninfo / IR / SEC) with the same combo matcher.
    docs = list(
        session.scalars(
            select(RawDocumentRow).where(RawDocumentRow.is_mock.is_(False)).limit(2000)
        ).all()
    )
    docs_in_window = []
    document_hits: list[dict[str, Any]] = []
    company_hits: set[str] = set()
    matched_sources: set[str] = set()
    for d in docs:
        ts = d.published_at or d.fetched_at
        if ts is None:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if not (start <= ts <= end):
            continue
        if not _doc_in_corpus(d.source_id):
            continue
        docs_in_window.append(d)
        blob = f"{d.title or ''} {d.summary or ''} {d.content or ''}".lower()
        matched, hit_terms = _match_event(blob, cfg.orders_1p6t)
        if not matched:
            continue
        for k in cfg.orders_1p6t.company_keywords:
            if _term_in_blob(blob, k):
                company_hits.add(k)
        matched_sources.add(d.source_id or "unknown")
        document_hits.append(
            {
                "document_id": d.content_hash or "",
                "title": (d.title or "")[:160],
                "source_id": d.source_id,
                "url": d.url,
                "matched_terms": hit_terms,
                # Never invent order amounts from document hits.
                "order_amount": None,
            }
        )

    search_meta = {
        "keywords": list(cfg.orders_1p6t.keywords),
        "product_route_keywords": list(cfg.orders_1p6t.product_route_keywords),
        "stage_keywords": list(cfg.orders_1p6t.stage_keywords),
        "company_keywords": list(cfg.orders_1p6t.company_keywords),
        "window_start": start.date().isoformat(),
        "window_end": as_of.isoformat(),
        "lookback_days": lb,
        "sources_expected": list(cfg.orders_1p6t.expected_sources),
        "sources_succeeded": succeeded,
        "sources_failed": failed,
        "documents_in_window": len(docs_in_window),
        "document_hits_n": len(document_hits),
        "company_hits": sorted(company_hits),
        "matched_sources": sorted(matched_sources),
    }

    events = list(session.scalars(select(EventRow)).all())
    buckets: dict[str, list[dict[str, Any]]] = {"confirmed": [], "media": [], "rumor": []}
    rejected = 0
    for e in events:
        ts = e.event_date or e.first_seen_at or e.created_at
        if ts is None:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        if ts < start or ts > end:
            continue
        blob = f"{e.title} {e.summary}".lower()
        matched, hit_terms = _match_event(blob, cfg.orders_1p6t)
        if not matched:
            # CCGP-only 光模块 tenders without stage → reject
            if "光模块" in blob and "中标" in blob and "1.6" not in blob:
                rejected += 1
            continue
        try:
            topic_list = [str(t).lower() for t in json.loads(e.topics_json or "[]")]
        except json.JSONDecodeError:
            topic_list = []
        et = (e.event_type or "").upper()
        hit_topic = bool(set(topic_list) & topics) or (
            (e.primary_topic or "").lower() in topics
        )
        hit_type = et in types if et else False
        amount = None
        amount_unit = None
        for m in _AMOUNT_RE.finditer(f"{e.title}\n{e.summary}"):
            try:
                amount = float(m.group(1).replace(",", ""))
            except ValueError:
                continue
            amount_unit = m.group(2) or ""
            break
        item = {
            "event_id": e.event_id,
            "title": (e.title or "")[:160],
            "event_type": e.event_type,
            "evidence_grade": e.evidence_grade or e.evidence_level,
            "event_status": e.event_status,
            "order_amount": amount,
            "order_amount_unit": amount_unit,
            "matched_terms": hit_terms,
            "hit_topic": hit_topic,
            "hit_type": hit_type,
            "stage": None,
        }
        try:
            jev = json.loads(e.jev_summary_json or "{}")
            item["stage"] = jev.get("J04_EVENT_STAGE") or jev.get("J04")
        except json.JSONDecodeError:
            pass
        buckets[_grade_bucket(item["evidence_grade"], item["event_status"])].append(item)

    counts = {k: len(v) for k, v in buckets.items()}
    total = sum(counts.values())
    flat = buckets["confirmed"] + buckets["media"] + buckets["rumor"]
    # Structured events = order/validation evidence; document hits are CONTEXT only.
    has_structured_evidence = total > 0
    has_document_context = len(document_hits) > 0

    if coll_status == "ERROR":
        data_status = "NOT_AVAILABLE"
        evidence_status = "UNKNOWN"
        display = "1.6T/订单监测采集失败（collection=ERROR）——不得解释为无事件"
        missing = "预定新闻/公告源全部失败，无法判断是否存在订单证据"
    elif total > 0:
        data_status = "PARTIAL" if coll_status == "PARTIAL" else "AVAILABLE"
        evidence_status = "AVAILABLE"
        display = (
            f"结构化事件 确认{counts['confirmed']}/媒体{counts['media']}/传闻{counts['rumor']} — "
            + "；".join(i["title"] for i in flat[:4])
        )
        if document_hits:
            display += f"；另有文档层线索 {len(document_hits)} 条（≠事件成立）"
        missing = None
    elif document_hits:
        # Collection may be COMPLETE, but document hit ≠ event established.
        data_status = "NOT_AVAILABLE"
        evidence_status = "UNKNOWN"
        display = (
            f"文档层线索 {len(document_hits)} 条（无结构化事件；"
            f"文档命中≠订单/验证成立）— "
            + "；".join(h["title"] for h in document_hits[:4])
        )
        missing = (
            "仅有文档层关键词线索，尚未形成结构化订单/客户验证事件；"
            "禁止将 available/采集成功解读为存在订单证据"
        )
    elif coll_status == "PARTIAL":
        data_status = "PARTIAL"
        evidence_status = "UNKNOWN"
        display = (
            "部分数据源失败（collection=PARTIAL）：窗口内暂无匹配订单/验证事件，"
            "不得解释为确认无订单"
        )
        missing = f"sources_failed={failed}; 检索无命中"
    elif coll_status == "COMPLETE":
        data_status = "NOT_AVAILABLE"
        evidence_status = "NOT_FOUND"
        display = (
            "监测完整（COMPLETE）且窗口内无结构化订单/客户验证事件"
            "（evidence=NOT_FOUND ≠ 确认产业无订单）"
        )
        missing = "完整采集后关键词组合未命中结构化事件"
    else:
        data_status = "NOT_AVAILABLE"
        evidence_status = "UNKNOWN"
        display = "采集状态未知，无法判定是否存在订单证据（UNKNOWN）"
        missing = "缺少 source_health，无法确认监测完整性"

    report = QualityReport(
        pipeline="orders_1p6t",
        as_of=as_of.isoformat(),
        sources_expected=list(cfg.orders_1p6t.expected_sources),
        sources_succeeded=succeeded,
        sources_failed=failed,
        documents_collected=len(docs_in_window),
        documents_after_dedup=len(docs_in_window),
        records_parsed=total,
        records_rejected=rejected,
        data_status=data_status,
        collection_status=coll_status,
        missing_reason=missing,
        extras={
            "search": search_meta,
            "document_hits": document_hits[:20],
            "evidence_status": evidence_status,
            "structured_events_n": total,
            "document_context_n": len(document_hits),
            "status_legend": {
                "collection_status": "源是否采到",
                "evidence_status": "结构化事件证据是否成立",
                "data_status": "正式结论区是否可用",
            },
        },
    )
    persist_quality_run(session, report)
    return {
        "status": data_status,
        "data_status": data_status,
        "collection_status": coll_status,
        "evidence_status": evidence_status,
        "display": display,
        "counts": counts,
        "items": flat[:20],
        "document_hits": document_hits[:20],
        "structured_events": flat[:20],
        "has_structured_evidence": has_structured_evidence,
        "has_document_context": has_document_context,
        # Backward-compatible alias: only structured evidence counts.
        "has_new_evidence": has_structured_evidence,
        "search": search_meta,
        "quality": report.to_dict(),
        "note": (
            "collection≠evidence；文档层命中与结构化事件分列；"
            "金额仅在原文明确披露时非 null"
        ),
    }
