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
from indusradar.db.models import EventEvidenceRow, EventRow
from indusradar.reports.status import (
    MISSING_SOFT,
    NO_EVIDENCE_JUDGMENT,
    NO_NEW,
    NOT_AVAILABLE,
    NOT_AVAILABLE_ZH,
)
from indusradar.schemas import Event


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

# Research-only statuses (master §6.4). Never auto-execute trades.
PORTFOLIO_STATUSES = frozenset(
    {"HOLD", "WATCH", "ADD_WATCH", "REDUCE_WATCH", "DEFER"}
)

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
) -> dict[str, Any]:
    """Per-entity §6.4 tracking record."""
    terms = entity_match_terms(entity)
    matched = [r for r in rows if event_mentions_entity(r, terms)]
    name = entity.name

    positive_signals: list[dict[str, Any]] = []
    negative_signals: list[dict[str, Any]] = []
    for r in matched:
        entry = _signal_entry(session, name, r)
        if _is_positive(r):
            positive_signals.append(entry)
        elif _is_negative(r):
            negative_signals.append(entry)

    # Prefer traceable signals in aggregates
    pos_trace = [s for s in positive_signals if s["traceable"]] or [
        s for s in positive_signals if not s["traceable"]
    ]
    neg_trace = [s for s in negative_signals if s["traceable"]] or [
        s for s in negative_signals if not s["traceable"]
    ]

    all_refs: list[str] = []
    for r in matched[:5]:
        all_refs.extend(evidence_refs_for(session, r.event_id, limit=2))

    status_block = suggest_portfolio_status(
        positive=positive_signals,
        negative=negative_signals,
        has_any_event=bool(matched),
    )

    if not matched:
        analysis = f"{name}: {MISSING_SOFT}（tracking_mode={entity.tracking_mode}）"
        display_status = NOT_AVAILABLE
    else:
        analysis = (
            f"{name}: 匹配 {len(matched)} 条窗口事件；"
            f"正面{len(positive_signals)}/负面{len(negative_signals)}；"
            f"配置建议={status_block['portfolio_status']}（研究向）"
        )
        display_status = "ok"

    return {
        "entity": name,
        "aliases": list(entity.aliases or []),
        "ticker": entity.ticker or "",
        "tracking_mode": entity.tracking_mode,
        "status": display_status,
        "new_positive_signals": positive_signals,
        "new_negative_signals": negative_signals,
        "valuation_change": _change_slot(
            session, matched, event_types=VALUATION_TYPES, keywords=VALUATION_KEYWORDS, field="valuation_change"
        ),
        "order_change": _change_slot(
            session, matched, event_types=ORDER_TYPES, keywords=ORDER_KEYWORDS, field="order_change"
        ),
        "customer_change": _change_slot(
            session, matched, event_types=CUSTOMER_TYPES, keywords=CUSTOMER_KEYWORDS, field="customer_change"
        ),
        "capacity_change": _change_slot(
            session, matched, event_types=CAPACITY_TYPES, keywords=CAPACITY_KEYWORDS, field="capacity_change"
        ),
        "technology_change": _change_slot(
            session, matched, event_types=TECHNOLOGY_TYPES, keywords=TECH_KEYWORDS, field="technology_change"
        ),
        "risk_change": _change_slot(
            session, matched, event_types=RISK_TYPES, keywords=RISK_KEYWORDS, field="risk_change"
        ),
        "evidence_refs": all_refs[:8],
        "analysis": analysis,
        "portfolio_status": status_block["portfolio_status"],
        "portfolio_status_meta": status_block,
        "matched_event_ids": [r.event_id for r in matched],
        "display": analysis,
        # Compact lines for legacy §4 aggregates
        "_positive_lines": [s["display"] for s in pos_trace if s.get("traceable")],
        "_negative_lines": [s["display"] for s in neg_trace if s.get("traceable")],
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
    """Daily §4 primary portfolio tracking — config pool, traceable signals."""
    enabled = [e for e in entities if e.enabled]
    per_entity: list[dict[str, Any]] = []
    positive: list[str] = []
    negative: list[str] = []
    changes: list[str] = []
    status_summary: list[dict[str, str]] = []

    for entity in enabled:
        rec = build_entity_tracking(session, entity, rows)
        change_lines = _entity_change_lines_from_record(rec)
        rec["_change_lines"] = change_lines
        # Drop internal helper keys from public-ish record while keeping aggregates
        public = {k: v for k, v in rec.items() if not k.startswith("_")}
        public["change_lines"] = change_lines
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

    return {
        "观察池": [e.name for e in enabled],
        "今日新增正面信号": positive or [NO_EVIDENCE_JUDGMENT],
        "今日新增负面信号": negative or [NO_EVIDENCE_JUDGMENT],
        "估值/订单/客户/产能最新变化": changes or [NOT_AVAILABLE_ZH],
        "当日配置判断": {
            "statuses": status_summary,
            "research_only": True,
            "disclaimer": "仅研究向 HOLD/WATCH/ADD_WATCH/REDUCE_WATCH/DEFER；不自动给出买卖指令",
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
            "一级组合信号须可追溯到事件证据；订单/客户/产能无证据→NOT_AVAILABLE；"
            "portfolio_status 仅为研究建议。"
        ),
    }
