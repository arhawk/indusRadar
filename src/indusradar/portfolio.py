"""Gap D — primary portfolio / watchlist daily tracking (architecture §6.4).

Config-driven entity pool only. Signals must cite event evidence; missing
order/customer/capacity fields stay NOT_AVAILABLE. portfolio_status values
are research-only suggestions (HOLD/WATCH/…); never trade instructions.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.config_loader import EntityConfig
from indusradar.db.models import DocumentLinkRow, EventEvidenceRow, EventRow, RawDocumentRow
from indusradar.reports.status import (
    MISSING_SOFT,
    NO_EVIDENCE_JUDGMENT,
    NO_NEW,
    NOT_AVAILABLE,
    NOT_AVAILABLE_ZH,
)
from indusradar.schemas import Event

# Research-only statuses (master §6.4). Never auto-execute trades.
PORTFOLIO_STATUSES = frozenset(
    {"HOLD", "WATCH", "ADD_WATCH", "REDUCE_WATCH", "DEFER"}
)
THESIS_STATUSES = frozenset(
    {"STRENGTHENING", "WEAKENING", "UNCHANGED", "INVALIDATED", "UNDETERMINED"}
)
_RUMOR_GRADES = frozenset({"E4", "E5", "D", "E"})
_STATUS_CHANGE = frozenset({"CONFIRMED", "UPDATED", "ESCALATED", "RESOLVED", "CONFLICTED"})


def event_line(row: EventRow) -> str:
    grade = row.evidence_grade or row.evidence_level or "?"
    status = row.event_status or "UNKNOWN"
    imp = row.importance_score
    imp_s = f" I={imp:.1f}" if imp is not None else ""
    return f"[{grade}/{status}{imp_s}] {row.title} ({row.event_id})"


def evidence_refs_for(session: Session, event_id: str, *, limit: int = 4) -> list[str]:
    links = list(
        session.scalars(
            select(EventEvidenceRow)
            .where(EventEvidenceRow.event_id == event_id)
            .order_by(EventEvidenceRow.id)
            .limit(limit)
        ).all()
    )
    out: list[str] = []
    for lnk in links:
        grade = lnk.evidence_grade or "?"
        excerpt = (lnk.evidence_excerpt or "")[:80]
        out.append(f"{lnk.document_id[:12]}… role={lnk.evidence_role} grade={grade} {excerpt}")
    return out


def independent_evidence_event_ids(session: Session, event_ids: list[str]) -> list[str]:
    """Keep event_ids that have non-reprint evidence; reprints do not add independence."""
    if not event_ids:
        return []
    evidence = list(
        session.scalars(
            select(EventEvidenceRow).where(EventEvidenceRow.event_id.in_(event_ids))
        ).all()
    )
    if not evidence:
        return []
    doc_ids = {e.document_id for e in evidence if e.document_id}
    docs = []
    if doc_ids:
        docs = list(
            session.scalars(
                select(RawDocumentRow).where(RawDocumentRow.content_hash.in_(doc_ids))
            ).all()
        )
    by_hash = {d.content_hash: d for d in docs}
    reprint_from: set[str] = set()
    if doc_ids:
        links = list(
            session.scalars(
                select(DocumentLinkRow).where(
                    DocumentLinkRow.from_content_hash.in_(doc_ids),
                    DocumentLinkRow.relation.in_(["reprint_of", "same_body"]),
                )
            ).all()
        )
        reprint_from = {ln.from_content_hash for ln in links}

    independent: list[str] = []
    for eid in event_ids:
        evs = [e for e in evidence if e.event_id == eid]
        if not evs:
            continue
        ok = False
        for e in evs:
            if (e.source_relationship or "").lower() in {"reprint", "same_body"}:
                continue
            if e.document_id in reprint_from:
                continue
            doc = by_hash.get(e.document_id)
            if doc is not None and doc.reprint_of_hash:
                continue
            ok = True
            break
        if ok:
            independent.append(eid)
    return independent


def research_frame_for(entity: EntityConfig) -> dict[str, Any]:
    """Core business / research logic; mark user hypotheses explicitly."""
    na = NOT_AVAILABLE_ZH
    hyp = entity.research_hypothesis or entity.note
    return {
        "company": entity.name,
        "chain_position": entity.chain_position or na,
        "products": list(entity.products or []) or [na],
        "research_logic": entity.research_logic or na,
        "demand_drivers": list(entity.demand_drivers or []) or [na],
        "core_risks": list(entity.core_risks or []) or [na],
        "user_research_hypothesis": hyp,
        "hypothesis_tag": "USER_RESEARCH_HYPOTHESIS" if hyp else None,
        "hypothesis_disclaimer": (
            "用户研究假设，未独立验证" if hyp else None
        ),
    }


def infer_thesis_status(
    *,
    matched: list[EventRow],
    supporting_ids: list[str],
    contradicting_ids: list[str],
    traceable_positive: int,
    traceable_negative: int,
) -> dict[str, Any]:
    """Python-only thesis_status — never treat no-news as UNCHANGED."""
    if not matched:
        return {
            "thesis_status": "UNDETERMINED",
            "thesis_change_reason": "窗口内无匹配事件，证据不足，无法判断投资逻辑变化",
        }
    if not supporting_ids and not contradicting_ids and not (
        traceable_positive or traceable_negative
    ):
        # Events exist but none independently evidenced / only rumor
        rumor_only = all(
            (r.evidence_grade or r.evidence_level or "E5").upper() in _RUMOR_GRADES
            for r in matched
        )
        return {
            "thesis_status": "UNDETERMINED",
            "thesis_change_reason": (
                "仅有传闻级或无独立证据事件，单一传闻不能改变投资逻辑"
                if rumor_only
                else "无可追溯独立证据，暂时无法判断"
            ),
        }

    # INVALIDATED only with strong contradicting evidence
    strong_invalid = False
    for r in matched:
        grade = (r.evidence_grade or r.evidence_level or "").upper()
        status = (r.event_status or "").upper()
        if r.event_id in contradicting_ids and grade in {"E1", "E2", "A", "B"}:
            if status == "CONFLICTED" or _is_negative(r):
                strong_invalid = True
                break
    if strong_invalid and contradicting_ids and not supporting_ids:
        return {
            "thesis_status": "INVALIDATED",
            "thesis_change_reason": "存在高等级反向证据，原有核心假设可能被推翻（需人工确认）",
        }

    if traceable_positive and traceable_negative:
        return {
            "thesis_status": "UNDETERMINED",
            "thesis_change_reason": "正负可追溯证据并存，冲突待复核，不单边判定增强/减弱",
        }
    if traceable_positive and not traceable_negative:
        return {
            "thesis_status": "STRENGTHENING",
            "thesis_change_reason": "有可追溯正面证据增强原有研究逻辑",
        }
    if traceable_negative and not traceable_positive:
        return {
            "thesis_status": "WEAKENING",
            "thesis_change_reason": "有可追溯负面证据削弱原有研究逻辑",
        }

    # Enough comparable mid-grade neutral info (no directional signal)
    mid_neutral = [
        r
        for r in matched
        if (r.evidence_grade or "").upper() in {"E2", "E3", "B", "C"}
        and not _is_positive(r)
        and not _is_negative(r)
    ]
    if mid_neutral and supporting_ids:
        return {
            "thesis_status": "UNCHANGED",
            "thesis_change_reason": "有足够信息比较且未发现实质性方向变化",
        }
    return {
        "thesis_status": "UNDETERMINED",
        "thesis_change_reason": "证据不足或方向不明，暂时无法判断",
    }

ORDER_TYPES = frozenset(
    {"ORDER", "CONTRACT", "BID_WINNING", "CUT_ORDER", "DELAY", "TENDER"}
)
CUSTOMER_TYPES = frozenset({"CUSTOMER_VALIDATION", "CUSTOMER_CHANGE"})
CAPACITY_TYPES = frozenset(
    {"CAPACITY_EXPANSION", "CAPACITY_RAMP", "MASS_PRODUCTION"}
)
TECHNOLOGY_TYPES = frozenset(
    {"PRODUCT_RELEASE", "TECHNOLOGY_ITERATION", "TECHNOLOGY_BREAKTHROUGH"}
)
VALUATION_TYPES = frozenset({"PRICE_CHANGE", "FINANCIAL_RESULT", "MANAGEMENT_GUIDANCE"})
RISK_TYPES = frozenset(
    {
        "EXPORT_RESTRICTION",
        "REGULATION",
        "CUT_ORDER",
        "ORDER_DECLINE_RISK",
        "CUSTOMER_CONCENTRATION_RISK",
        "CAPACITY_OVEREXPANSION_RISK",
    }
)

ORDER_KEYWORDS = ("订单", "中标", "合同", "招标", "砍单", "延期", "order", "contract")
CUSTOMER_KEYWORDS = ("客户", "导入", "认证", "定点", "customer", "design win")
CAPACITY_KEYWORDS = ("产能", "扩产", "稼动", "量产", "capacity", "ramp")
TECH_KEYWORDS = ("技术", "迭代", "新品", "参数", "工艺", "release")
VALUATION_KEYWORDS = ("估值", "指引", "财报", "业绩", "asp", "价格")
RISK_KEYWORDS = ("管制", "制裁", "风险", "实体清单", "制裁", "export", "restriction")


def _parse_entities(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    out: list[str] = []
    for item in data:
        if isinstance(item, str):
            out.append(item)
        elif isinstance(item, dict):
            name = item.get("name") or item.get("entity") or item.get("id")
            if name:
                out.append(str(name))
    return out


def entity_match_terms(entity: EntityConfig | str, *, aliases: list[str] | None = None) -> list[str]:
    if isinstance(entity, EntityConfig):
        terms = [entity.name, *(entity.aliases or [])]
        if entity.ticker:
            terms.append(entity.ticker)
    else:
        terms = [entity, *(aliases or [])]
    return [t for t in terms if t and str(t).strip()]


def event_mentions_entity(row: EventRow, terms: list[str]) -> bool:
    if not terms:
        return False
    blob_parts = [
        row.title or "",
        row.summary or "",
        row.entities_json or "",
        " ".join(_parse_entities(row.entities_json)),
    ]
    blob = " ".join(blob_parts)
    return any(term in blob for term in terms)


def _direction(row: EventRow) -> str:
    return (row.impact_direction or row.direction or "").upper()


def _is_positive(row: EventRow) -> bool:
    d = _direction(row)
    return "POSITIVE" in d or d in {"UP", "BULLISH"}


def _is_negative(row: EventRow) -> bool:
    d = _direction(row)
    return "NEGATIVE" in d or d in {"DOWN", "BEARISH"}


def _etype(row: EventRow) -> str:
    return (row.event_type or "").upper()


def _keyword_hit(row: EventRow, keywords: tuple[str, ...]) -> bool:
    blob = f"{row.title or ''} {row.summary or ''}".lower()
    return any(k.lower() in blob for k in keywords)


def _change_slot(
    session: Session,
    rows: list[EventRow],
    *,
    event_types: frozenset[str],
    keywords: tuple[str, ...],
    field: str,
) -> dict[str, Any]:
    """Evidence-backed change slot; else NOT_AVAILABLE (no invented numbers)."""
    hits = [
        r
        for r in rows
        if _etype(r) in event_types or _keyword_hit(r, keywords)
    ]
    # Prefer typed matches; keyword-only still needs evidence refs to surface.
    typed = [r for r in hits if _etype(r) in event_types]
    candidates = typed or hits
    with_refs: list[tuple[EventRow, list[str]]] = []
    for r in candidates:
        refs = evidence_refs_for(session, r.event_id, limit=2)
        if refs:
            with_refs.append((r, refs))
    if not with_refs:
        return {
            "field": field,
            "value": None,
            "status": NOT_AVAILABLE,
            "display": NOT_AVAILABLE_ZH,
            "evidence_refs": [],
            "event_ids": [],
            "note": "窗口内无带证据的相关事件，禁止编造订单/客户/产能量化",
        }
    top, refs = with_refs[0]
    return {
        "field": field,
        "value": event_line(top),
        "status": "ok",
        "display": event_line(top),
        "evidence_refs": refs,
        "event_ids": [top.event_id],
        "event_type": top.event_type,
        "impact_direction": top.impact_direction or top.direction,
    }


def _signal_entry(session: Session, entity_name: str, row: EventRow) -> dict[str, Any]:
    refs = evidence_refs_for(session, row.event_id, limit=3)
    return {
        "entity": entity_name,
        "event_id": row.event_id,
        "title": row.title,
        "event_type": row.event_type,
        "impact_direction": row.impact_direction or row.direction,
        "evidence_grade": row.evidence_grade or row.evidence_level,
        "importance_score": row.importance_score,
        "display": f"{entity_name}: {event_line(row)}",
        "evidence_refs": refs,
        "traceable": bool(refs),
    }


def suggest_portfolio_status(
    *,
    positive: list[dict[str, Any]],
    negative: list[dict[str, Any]],
    has_any_event: bool,
) -> dict[str, Any]:
    """Research-only status suggestion from evidence-backed signals."""
    pos_ok = [s for s in positive if s.get("traceable")]
    neg_ok = [s for s in negative if s.get("traceable")]

    if not has_any_event:
        status = "DEFER"
        rationale = "窗口内无匹配事件；研究建议暂缓判定（非交易指令）"
    elif pos_ok and not neg_ok:
        status = "ADD_WATCH"
        rationale = "仅有可追溯正面信号；研究建议提高观察优先级（非买入指令）"
    elif neg_ok and not pos_ok:
        status = "REDUCE_WATCH"
        rationale = "仅有可追溯负面信号；研究建议降低观察优先级（非卖出指令）"
    elif pos_ok and neg_ok:
        status = "WATCH"
        rationale = "正负信号并存；保持研究观察，需人工复核"
    elif has_any_event:
        status = "HOLD"
        rationale = "有事件但方向不明或证据不足；维持观察池关注（非持仓指令）"
    else:
        status = "DEFER"
        rationale = NO_EVIDENCE_JUDGMENT

    assert status in PORTFOLIO_STATUSES
    return {
        "portfolio_status": status,
        "research_only": True,
        "disclaimer": "研究建议，不能自动执行交易",
        "rationale": rationale,
    }


def build_entity_tracking(
    session: Session,
    entity: EntityConfig,
    rows: list[EventRow],
    *,
    period_new_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Per-entity investment tracking + thesis_status (daily §4)."""
    terms = entity_match_terms(entity)
    matched = [r for r in rows if event_mentions_entity(r, terms)]
    name = entity.name
    new_ids = period_new_ids or set()
    today_rows = [r for r in matched if (not new_ids) or r.event_id in new_ids]

    positive_signals: list[dict[str, Any]] = []
    negative_signals: list[dict[str, Any]] = []
    neutral_signals: list[dict[str, Any]] = []
    status_changes: list[dict[str, Any]] = []
    for r in today_rows:
        entry = _signal_entry(session, name, r)
        if _is_positive(r):
            positive_signals.append(entry)
        elif _is_negative(r):
            negative_signals.append(entry)
        else:
            neutral_signals.append(entry)
        if (r.event_status or "").upper() in _STATUS_CHANGE:
            status_changes.append(entry)

    pos_trace = [s for s in positive_signals if s["traceable"]]
    neg_trace = [s for s in negative_signals if s["traceable"]]

    supporting = independent_evidence_event_ids(
        session, [s["event_id"] for s in pos_trace]
    )
    contradicting = independent_evidence_event_ids(
        session, [s["event_id"] for s in neg_trace]
    )
    # Also count any matched event with independent evidence for UNCHANGED path
    all_indep = independent_evidence_event_ids(
        session, [r.event_id for r in matched]
    )

    thesis = infer_thesis_status(
        matched=matched,
        supporting_ids=supporting,
        contradicting_ids=contradicting,
        traceable_positive=len(pos_trace),
        traceable_negative=len(neg_trace),
    )
    # If we only have independent neutral mid-grade evidence, allow UNCHANGED via supporting_ids
    if (
        thesis["thesis_status"] == "UNDETERMINED"
        and all_indep
        and not pos_trace
        and not neg_trace
    ):
        mid = [
            r
            for r in matched
            if r.event_id in all_indep
            and (r.evidence_grade or "").upper() in {"E2", "E3", "B", "C"}
        ]
        if mid:
            thesis = {
                "thesis_status": "UNCHANGED",
                "thesis_change_reason": "有足够信息比较且未发现实质性方向变化",
            }

    all_refs: list[str] = []
    for r in matched[:5]:
        all_refs.extend(evidence_refs_for(session, r.event_id, limit=2))

    status_block = suggest_portfolio_status(
        positive=positive_signals,
        negative=negative_signals,
        has_any_event=bool(matched),
    )

    order_change = _change_slot(
        session, matched, event_types=ORDER_TYPES, keywords=ORDER_KEYWORDS, field="order_change"
    )
    customer_change = _change_slot(
        session, matched, event_types=CUSTOMER_TYPES, keywords=CUSTOMER_KEYWORDS, field="customer_change"
    )
    capacity_change = _change_slot(
        session, matched, event_types=CAPACITY_TYPES, keywords=CAPACITY_KEYWORDS, field="capacity_change"
    )
    technology_change = _change_slot(
        session, matched, event_types=TECHNOLOGY_TYPES, keywords=TECH_KEYWORDS, field="technology_change"
    )
    valuation_change = _change_slot(
        session, matched, event_types=VALUATION_TYPES, keywords=VALUATION_KEYWORDS, field="valuation_change"
    )
    risk_change = _change_slot(
        session, matched, event_types=RISK_TYPES, keywords=RISK_KEYWORDS, field="risk_change"
    )

    open_questions: list[str] = []
    for slot_name, slot in (
        ("订单与合同", order_change),
        ("客户验证与客户变化", customer_change),
        ("产品与技术路线", technology_change),
        ("产能与量产进展", capacity_change),
        ("收入/业绩/估值相关", valuation_change),
    ):
        if slot.get("status") == NOT_AVAILABLE:
            open_questions.append(f"{slot_name}：窗口内无带证据披露（NOT_AVAILABLE）")
    if thesis["thesis_status"] == "UNDETERMINED" and pos_trace and neg_trace:
        open_questions.append("正负证据冲突，需人工复核")

    frame = research_frame_for(entity)
    if not matched:
        analysis = (
            f"{name}: thesis={thesis['thesis_status']}；"
            f"{MISSING_SOFT}（tracking_mode={entity.tracking_mode}）"
        )
        display_status = NOT_AVAILABLE
    else:
        analysis = (
            f"{name}: thesis={thesis['thesis_status']}；"
            f"匹配 {len(matched)} 条；今日正{len(positive_signals)}/负{len(negative_signals)}；"
            f"portfolio_status={status_block['portfolio_status']}（辅助）"
        )
        display_status = "ok"

    return {
        "entity": name,
        "aliases": list(entity.aliases or []),
        "ticker": entity.ticker or "",
        "tracking_mode": entity.tracking_mode,
        "status": display_status,
        "research_frame": frame,
        "today": {
            "positive": positive_signals,
            "negative": negative_signals,
            "neutral": neutral_signals,
            "status_changes": status_changes,
        },
        "new_positive_signals": positive_signals,
        "new_negative_signals": negative_signals,
        "ops": {
            "order": order_change,
            "customer": customer_change,
            "product": technology_change,
            "capacity": capacity_change,
            "valuation": valuation_change,
            "risk": risk_change,
        },
        "valuation_change": valuation_change,
        "order_change": order_change,
        "customer_change": customer_change,
        "capacity_change": capacity_change,
        "technology_change": technology_change,
        "risk_change": risk_change,
        "thesis_status": thesis["thesis_status"],
        "thesis_change_reason": thesis["thesis_change_reason"],
        "supporting_evidence_ids": supporting,
        "contradicting_evidence_ids": contradicting,
        "open_questions": open_questions,
        "next_verification": open_questions[:4] or ["继续监测公开披露与订单/验证进展"],
        "evidence_refs": all_refs[:8],
        "analysis": analysis,
        "portfolio_status": status_block["portfolio_status"],
        "portfolio_status_meta": status_block,
        "matched_event_ids": [r.event_id for r in matched],
        "display": analysis,
        "_positive_lines": [s["display"] for s in pos_trace],
        "_negative_lines": [s["display"] for s in neg_trace],
    }


def _entity_change_lines_from_record(rec: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    for key in (
        "order_change",
        "customer_change",
        "capacity_change",
        "valuation_change",
        "technology_change",
        "risk_change",
    ):
        slot = rec.get(key) or {}
        if isinstance(slot, dict) and slot.get("status") == "ok" and slot.get("display"):
            lines.append(f"{rec['entity']}/{key}: {slot['display']}")
    return lines


def build_portfolio_section(
    session: Session,
    rows: list[EventRow],
    *,
    entities: list[EntityConfig],
    period_new: list[Event],
    ongoing: list[Event],
) -> dict[str, Any]:
    """Daily §4 — investment tracking with thesis_status (research, not trading)."""
    enabled = [e for e in entities if e.enabled]
    per_entity: list[dict[str, Any]] = []
    positive: list[str] = []
    negative: list[str] = []
    changes: list[str] = []
    status_summary: list[dict[str, str]] = []
    thesis_summary: list[dict[str, str]] = []
    period_new_ids = {e.event_id for e in period_new}

    for entity in enabled:
        rec = build_entity_tracking(
            session, entity, rows, period_new_ids=period_new_ids
        )
        change_lines = _entity_change_lines_from_record(rec)
        rec["_change_lines"] = change_lines
        public = {k: v for k, v in rec.items() if not k.startswith("_")}
        public["change_lines"] = change_lines
        # Compact display order for render: today → logic → evidence → thesis → next
        public["display_blocks"] = {
            "今日变化": public.get("today"),
            "核心投资逻辑": public.get("research_frame"),
            "正面证据": public.get("supporting_evidence_ids"),
            "负面证据": public.get("contradicting_evidence_ids"),
            "投资逻辑状态": {
                "thesis_status": public.get("thesis_status"),
                "reason": public.get("thesis_change_reason"),
                "portfolio_status_aux": public.get("portfolio_status"),
            },
            "下一步验证": public.get("next_verification"),
        }
        per_entity.append(public)
        positive.extend(rec.get("_positive_lines") or [])
        negative.extend(rec.get("_negative_lines") or [])
        changes.extend(change_lines)
        status_summary.append(
            {
                "entity": entity.name,
                "portfolio_status": rec["portfolio_status"],
                "research_only": "true",
            }
        )
        thesis_summary.append(
            {
                "entity": entity.name,
                "thesis_status": rec["thesis_status"],
                "reason": rec["thesis_change_reason"],
            }
        )

    return {
        "标题说明": "一级组合标的投资跟踪与研究判断",
        "观察池": [e.name for e in enabled],
        "今日新增正面信号": positive or [NO_EVIDENCE_JUDGMENT],
        "今日新增负面信号": negative or [NO_EVIDENCE_JUDGMENT],
        "估值/订单/客户/产能最新变化": changes or [NOT_AVAILABLE_ZH],
        "投资逻辑状态汇总": thesis_summary,
        "当日配置判断": {
            "statuses": status_summary,
            "research_only": True,
            "disclaimer": "仅研究向 HOLD/WATCH/ADD_WATCH/REDUCE_WATCH/DEFER；不自动给出买卖指令；portfolio_status 为辅助字段，不能代替 thesis_status",
            "display": "仅待人工审核观察，不自动给出买卖指令",
        },
        "分标的线索": per_entity,
        "本期新增事件": [
            f"[{e.evidence_level.value}] {e.title} ({e.event_id})" for e in period_new[:12]
        ]
        or [NO_NEW],
        "持续跟踪（窗口内非当日）": [
            f"[{e.evidence_level.value}] {e.title} ({e.event_id})" for e in ongoing[:8]
        ]
        or [NO_NEW],
        "_policy": (
            "thesis_status 由 Python 规则判定：无证据≠UNCHANGED；"
            "转载不重复计独立证据；portfolio_status 仅为辅助研究建议。"
        ),
    }
