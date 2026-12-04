"""Phase 5 daily outline helpers — industry / portfolio / risk / catalysts.

Hard numeric industry fields stay NOT_AVAILABLE unless a structured source exists.
Event-backed slots cite evidence; never invent prices, amounts, or 0–10 risk scores.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import EventEvidenceRow, EventRow, GptAnalysisRow
from indusradar.industry_hard import (
    FIELD_HBM3E,
    FIELD_OPTICAL_800G,
    FIELD_TENDER_AMOUNT,
    FIELD_UTILIZATION,
    hard_field_slot,
    tender_amount_slot,
)
from indusradar.quality import allow_as_fact
from indusradar.reports.status import (
    MISSING_SOFT,
    NO_EVIDENCE_JUDGMENT,
    NO_NEW,
    NOT_AVAILABLE_ZH,
)
from indusradar.schemas import Event


def hard_unavailable(field: str) -> dict[str, str]:
    """Structured hard-field slot — never invent a number."""
    return {
        "value": None,
        "status": "NOT_AVAILABLE",
        "display": NOT_AVAILABLE_ZH,
        "field": field,
        "note": "无结构化公开报价/披露入库，禁止用模型编造",
    }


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


def pick_event_rows(
    rows: list[EventRow],
    *,
    topics: set[str] | None = None,
    keywords: tuple[str, ...] = (),
    event_types: set[str] | None = None,
    require_keyword: bool = False,
    limit: int = 3,
) -> list[EventRow]:
    hits: list[EventRow] = []
    for r in rows:
        blob = f"{r.title} {r.summary} {r.primary_topic or ''} {r.event_type or ''}".lower()
        topic_hit = False
        if topics:
            try:
                topic_list = json.loads(r.topics_json or "[]")
            except json.JSONDecodeError:
                topic_list = []
            pt = (r.primary_topic or "").upper()
            topic_hit = bool(topics.intersection({str(t).upper() for t in topic_list})) or (
                pt in {t.upper() for t in topics}
            ) or any(t.lower() in blob for t in topics)
        kw_hit = any(k.lower() in blob for k in keywords) if keywords else False
        type_hit = False
        if event_types and r.event_type:
            type_hit = r.event_type.upper() in {t.upper() for t in event_types}
        if require_keyword and keywords and not kw_hit:
            continue
        if topics and not (topic_hit or kw_hit or type_hit):
            continue
        if event_types and not type_hit and not kw_hit:
            continue
        if not topics and not keywords and not event_types:
            hits.append(r)
        elif topic_hit or kw_hit or type_hit:
            hits.append(r)
        if len(hits) >= limit:
            break
    return hits


def format_event_hits(session: Session, rows: list[EventRow]) -> str:
    if not rows:
        return NOT_AVAILABLE_ZH
    parts: list[str] = []
    for r in rows:
        refs = evidence_refs_for(session, r.event_id, limit=2)
        ref_s = f" | evidence: {'; '.join(refs)}" if refs else ""
        parts.append(event_line(r) + ref_s)
    return "；".join(parts)


def industry_section(
    session: Session,
    rows: list[EventRow],
    *,
    as_of: date | None = None,
) -> dict[str, Any]:
    """§3 industry slots — hard numbers from industry_hard; else NOT_AVAILABLE."""
    day = as_of or date.today()
    cut_hits = pick_event_rows(
        rows,
        keywords=("砍单", "延期", "cut order", "delay", "取消订单"),
        event_types={"CUT_ORDER", "DELAY"},
    )
    tender = tender_amount_slot(
        session,
        start=day - timedelta(days=7),
        end=day,
        field_id=FIELD_TENDER_AMOUNT,
    )
    util_slot = hard_field_slot(session, FIELD_UTILIZATION, as_of=day)
    # Utilization hard % stays NOT_AVAILABLE; keep event clues as separate narrative.
    util_events = format_event_hits(
        session,
        pick_event_rows(
            rows,
            topics={"HBM", "ADVANCED_PACKAGING", "hbm_packaging"},
            keywords=("封测", "稼动率", "cowos", "hbm", "先进封装"),
        ),
    )
    return {
        "光模块": {
            "800G最新报价变动": hard_field_slot(session, FIELD_OPTICAL_800G, as_of=day),
            "1.6T订单传闻/实锤": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"OPTICAL_MODULE", "OPTICAL_CHIP", "optical"},
                    keywords=("1.6t", "800g", "光模块", "光芯片", "cpo", "订单"),
                    event_types={"ORDER", "CONTRACT", "BID_WINNING", "CUSTOMER_VALIDATION"},
                ),
            ),
            "海外大厂资本开支传闻": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"AI_CAPEX", "ai_compute"},
                    keywords=("资本开支", "capex", "资本支出", "云厂商"),
                    event_types={"CAPEX", "MANAGEMENT_GUIDANCE", "FINANCIAL_RESULT"},
                ),
            ),
            "砍单/延期传闻（有/无）": (
                format_event_hits(session, cut_hits)
                if cut_hits
                else "无窗口内公开砍单/延期事件（不等于确认无风险）"
            ),
        },
        "HBM/存储": {
            "HBM3E现货价格波动": hard_field_slot(session, FIELD_HBM3E, as_of=day),
            "封测稼动率": util_slot,
            "封测稼动率传闻": util_events,
            "国内新产能进度": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"HBM", "MEMORY", "CAPACITY_EXPANSION"},
                    keywords=("hbm产能", "扩产", "新产能", "量产"),
                    event_types={"CAPACITY_EXPANSION", "CAPACITY_RAMP", "MASS_PRODUCTION"},
                ),
            ),
        },
        "半导体设备/材料": {
            "出口管制最新动态": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"EXPORT_CONTROL", "GEOPOLITICS", "equipment"},
                    keywords=("出口管制", "实体清单", "bis", "export control", "制裁"),
                    event_types={"EXPORT_RESTRICTION", "REGULATION"},
                ),
            ),
            "国产设备招标落地金额": tender,
            "新凯来/同类设备行业消息": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"SEMICONDUCTOR_EQUIPMENT", "equipment"},
                    keywords=("新凯来", "半导体设备", "刻蚀", "薄膜沉积", "招标"),
                    event_types={"TENDER", "BID_WINNING", "PRODUCT_RELEASE"},
                ),
            ),
        },
        "AI SSD/推理算力": {
            "寅谱/瞬元最新参数对标动态": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"AI_SSD", "INFERENCE_COMPUTE", "ai_storage"},
                    keywords=("寅谱", "瞬元", "ai ssd", "推理算力"),
                ),
            ),
            "主控（英韧/忆芯/群联）最新迭代": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"AI_SSD", "ai_storage"},
                    keywords=("英韧", "忆芯", "群联", "主控"),
                    event_types={"PRODUCT_RELEASE", "TECHNOLOGY_ITERATION"},
                ),
            ),
        },
        "_hard_fields_policy": (
            "报价/金额/稼动率等硬核数字仅来自结构化采集；缺失一律 NOT_AVAILABLE，"
            "不得用 Jev/GPT 填数。招标落地金额来自 CCGP 中标/成交公告解析汇总。"
        ),
    }


def portfolio_section(
    session: Session,
    rows: list[EventRow],
    *,
    entity_names: list[str],
    period_new: list[Event],
    ongoing: list[Event],
) -> dict[str, Any]:
    """§4 primary portfolio tracking with evidence refs where events exist."""
    per_entity: list[dict[str, Any]] = []
    positive: list[str] = []
    negative: list[str] = []
    changes: list[str] = []

    for name in entity_names:
        matched = [
            r
            for r in rows
            if name in (r.title or "")
            or name in (r.summary or "")
            or name in (r.entities_json or "")
        ]
        if not matched:
            per_entity.append(
                {
                    "entity": name,
                    "status": "NOT_AVAILABLE",
                    "display": f"{name}: {MISSING_SOFT}（tracking_mode=news_only）",
                    "evidence_refs": [],
                }
            )
            continue
        top = matched[0]
        refs = evidence_refs_for(session, top.event_id)
        direction = (top.impact_direction or top.direction or "").upper()
        line = event_line(top)
        per_entity.append(
            {
                "entity": name,
                "status": "ok",
                "display": f"{name}: {line}",
                "evidence_refs": refs,
                "event_id": top.event_id,
                "evidence_grade": top.evidence_grade,
            }
        )
        if any(x in direction for x in ("POSITIVE", "positive")):
            positive.append(f"{name}: {line}")
        elif any(x in direction for x in ("NEGATIVE", "negative")):
            negative.append(f"{name}: {line}")
        if top.event_type in {
            "ORDER",
            "CUSTOMER_VALIDATION",
            "CAPACITY_EXPANSION",
            "PRICE_CHANGE",
            "CONTRACT",
            "BID_WINNING",
        }:
            changes.append(f"{name}: {line}")

    return {
        "观察池": entity_names,
        "今日新增正面信号": positive or [NO_EVIDENCE_JUDGMENT],
        "今日新增负面信号": negative or [NO_EVIDENCE_JUDGMENT],
        "估值/订单/客户/产能最新变化": changes or [NOT_AVAILABLE_ZH],
        "当日配置判断": "仅待人工审核观察，不自动给出买卖指令",
        "分标的线索": per_entity,
        "本期新增事件": [
            f"[{e.evidence_level.value}] {e.title} ({e.event_id})" for e in period_new[:12]
        ]
        or [NO_NEW],
        "持续跟踪（窗口内非当日）": [
            f"[{e.evidence_level.value}] {e.title} ({e.event_id})" for e in ongoing[:8]
        ]
        or [NO_NEW],
    }


def risk_section(session: Session, rows: list[EventRow]) -> dict[str, Any]:
    """§5 geo/macro risk — evidence-linked notes; no invented 0–10 scores."""
    cut = pick_event_rows(
        rows,
        topics={"EXPORT_CONTROL", "GEOPOLITICS"},
        keywords=("出口管制", "实体清单", "切割", "制裁", "export"),
        event_types={"EXPORT_RESTRICTION", "REGULATION"},
        limit=5,
    )
    fed = pick_event_rows(
        rows,
        topics={"MONETARY", "MACRO"},
        keywords=("美联储", "fed", "降息", "加息", "流动性", "fomc"),
        limit=5,
    )
    order_cut = pick_event_rows(
        rows,
        keywords=("砍单", "cut order", "需求下滑", "订单取消"),
        event_types={"CUT_ORDER", "DELAY"},
        limit=5,
    )
    policy = pick_event_rows(
        rows,
        topics={"MACRO"},
        keywords=("产业政策", "补贴", "国产替代", "专项债", "对冲"),
        event_types={"REGULATION"},
        limit=5,
    )

    def slot(label: str, hits: list[EventRow]) -> dict[str, Any]:
        if not hits:
            return {
                "score": None,
                "score_status": "NOT_AVAILABLE",
                "display": f"{MISSING_SOFT}（无0–10模型，不做伪精确打分）",
                "evidence_refs": [],
                "events": [],
            }
        refs: list[str] = []
        events_out: list[str] = []
        for h in hits:
            events_out.append(event_line(h))
            refs.extend(evidence_refs_for(session, h.event_id, limit=2))
        return {
            "score": None,
            "score_status": "NOT_SCORED",
            "display": "；".join(events_out),
            "evidence_refs": refs[:8],
            "events": [h.event_id for h in hits],
            "note": f"{label}：有事件线索但未启用量化评分公式",
        }

    return {
        "海外切割风险": slot("海外切割", cut),
        "美联储流动性风险": slot("美联储流动性", fed),
        "海外砍单风险": slot("海外砍单", order_cut),
        "国内对冲政策力度": slot("国内政策", policy),
        "说明": (
            "风险分项不输出伪精确 0–10；有事件则附 evidence_refs。"
            "评分公式未配置时 score=null / NOT_AVAILABLE。"
        ),
    }


def catalysts_from_events(rows: list[EventRow], *, limit: int = 5) -> list[str]:
    """§6 catalyst list from high-importance / high-evidence events."""
    ranked = sorted(
        rows,
        key=lambda r: (
            r.importance_score is not None,
            r.importance_score or -1.0,
            (r.evidence_grade or "E5"),
        ),
        reverse=True,
    )
    out: list[str] = []
    for r in ranked:
        grade = (r.evidence_grade or "").upper()
        imp = r.importance_score
        if grade in {"E1", "E2", "E3"} or (imp is not None and imp >= 6.0) or r.gpt_upgraded:
            out.append(f"跟踪 {event_line(r)}")
        if len(out) >= limit:
            break
    if not out:
        return [
            "核对已披露日程与监管文件（无公开日程则本项为 NOT_AVAILABLE）",
            "观察美股算力相关标的是否延续当日涨跌方向（价格观察，非投资建议）",
            "补齐产业硬核字段的公开来源（若仍无则保持 NOT_AVAILABLE）",
        ]
    while len(out) < 3:
        out.append("继续核验窗口内高证据事件的后续披露（无新增则保持观察）")
    return out[:limit]


def core_from_gpt(
    session: Session,
    rows: list[EventRow],
) -> dict[str, str]:
    """Pull latest GPT deep-analysis snippets into soft core fields when present."""
    upgraded = [r for r in rows if r.gpt_upgraded]
    if not upgraded:
        return {}
    top = upgraded[0]
    analysis_row = session.scalar(
        select(GptAnalysisRow)
        .where(
            GptAnalysisRow.event_id == top.event_id,
            GptAnalysisRow.status == "ok",
        )
        .order_by(GptAnalysisRow.created_at.desc())
        .limit(1)
    )
    if not analysis_row:
        return {}
    try:
        payload = json.loads(analysis_row.analysis_json or "{}")
    except json.JSONDecodeError:
        return {}
    summary = payload.get("summary")
    out: dict[str, str] = {}
    if summary:
        out["核心驱动"] = f"{summary}（来自 GPT deep_research / {top.event_id}）"
    gap = payload.get("expectation_gap") or {}
    if isinstance(gap, dict) and gap.get("gap_assessment"):
        out["当日最大超预期点"] = str(gap["gap_assessment"])
    risks = payload.get("risk_explain") or []
    if isinstance(risks, list) and risks:
        first = risks[0]
        if isinstance(first, dict) and first.get("mechanism"):
            out["当日最大利空点"] = str(first["mechanism"])
    return out


def legacy_industry_from_events(events: list[Event]) -> dict[str, Any]:
    """Fallback when no EventRow phase-4 fields (schema Event only)."""

    def pick(
        topic_ids: set[str],
        keywords: tuple[str, ...],
        *,
        require_keyword: bool = True,
        limit: int = 3,
    ) -> str:
        hits: list[str] = []
        for e in events:
            blob = (e.title + " " + e.summary).lower()
            topic_hit = bool(topic_ids.intersection(set(e.topics)))
            kw_hit = any(k.lower() in blob for k in keywords)
            if require_keyword and not kw_hit:
                continue
            if not topic_hit and not kw_hit:
                continue
            flag = "可作事实候选" if allow_as_fact(e) else "传闻/待核实"
            hits.append(f"[{e.evidence_level.value}/{flag}] {e.title} ({e.event_id})")
            if len(hits) >= limit:
                break
        return "；".join(hits) if hits else NOT_AVAILABLE_ZH

    return {
        "光模块": {
            "800G最新报价变动": hard_unavailable("optical_800g_quote"),
            "1.6T订单传闻/实锤": pick({"optical"}, ("1.6t", "800g", "光模块", "光芯片", "cpo")),
            "海外大厂资本开支传闻": pick(
                {"ai_compute"}, ("资本开支", "capex", "资本支出", "云厂商开支")
            ),
            "砍单/延期传闻（有/无）": pick(
                {"optical", "ai_compute"}, ("砍单", "延期交付", "取消订单", "order cut")
            ),
        },
        "HBM/存储": {
            "HBM3E现货价格波动": hard_unavailable("hbm3e_spot_price"),
            "封测稼动率传闻": pick(
                {"hbm_packaging"}, ("封测", "稼动率", "cowos", "hbm", "先进封装")
            ),
            "国内新产能进度": pick(
                {"hbm_packaging"}, ("hbm产能", "扩产", "新产能", "量产进度")
            ),
        },
        "半导体设备/材料": {
            "出口管制最新动态": pick(
                {"equipment"},
                ("出口管制", "实体清单", "bis", "export control", "制裁半导体"),
            ),
            "国产设备招标落地金额": hard_unavailable("domestic_equipment_tender_amount"),
            "新凯来/同类设备行业消息": pick(
                {"equipment"}, ("新凯来", "半导体设备", "刻蚀设备", "薄膜沉积")
            ),
        },
        "AI SSD/推理算力": {
            "寅谱/瞬元最新参数对标动态": pick(
                {"ai_storage"}, ("寅谱", "瞬元", "ai ssd", "推理算力")
            ),
            "主控（英韧/忆芯/群联）最新迭代": pick(
                {"ai_storage"}, ("英韧", "忆芯", "群联", "主控芯片")
            ),
        },
    }
