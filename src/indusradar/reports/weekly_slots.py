"""Phase 6 weekly outline helpers — segment §8 slots, scenarios as假设, event history.

Gap F: deepen segments with absolute event counts / evidence; never invent ratios
without a reliable denominator (砍单比例、国产替代导入比例、良率% 等保持 NOT_AVAILABLE).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from indusradar.db.models import EventRow
from indusradar.industry_hard import (
    FIELD_HBM3E,
    FIELD_OPTICAL_800G,
    FIELD_TENDER_AMOUNT,
    FIELD_UTILIZATION,
    hard_field_slot,
    tender_amount_slot,
)
from indusradar.reports.daily_slots import (
    evidence_refs_for,
    format_event_hits,
    pick_event_rows,
)
from indusradar.reports.status import NO_NEW, NOT_AVAILABLE_ZH

# Master §8.9 — all scenario stress must carry this tag.
ASSUMPTION_TAG = "【假设推演｜非事实｜非收益预测】"

RATIO_DENOMINATOR_NOTE = (
    "无可靠分母/统计口径，禁止输出比例；可给出事件条数与证据线索"
)


def hard_na(field: str, *, note: str | None = None) -> dict[str, Any]:
    return {
        "value": None,
        "status": "NOT_AVAILABLE",
        "display": NOT_AVAILABLE_ZH,
        "field": field,
        "note": note or "周报复用已有数据；无结构化源不编造",
    }


def ratio_na(field: str) -> dict[str, Any]:
    """Hard NOT_AVAILABLE for ratio fields that need an explicit denominator."""
    return hard_na(field, note=RATIO_DENOMINATOR_NOTE)


def event_clue_slot(
    session: Session,
    rows: list[EventRow],
    *,
    empty_note: str = "无窗口内公开事件（≠确认无风险）",
) -> dict[str, Any]:
    """Structured event clue: absolute count OK; no implied ratio."""
    if not rows:
        return {
            "status": "empty",
            "display": empty_note,
            "event_count": 0,
            "event_ids": [],
            "lines": [],
            "evidence_refs": [],
        }
    lines = []
    evidence: list[str] = []
    ids: list[str] = []
    for r in rows:
        ids.append(r.event_id)
        refs = evidence_refs_for(session, r.event_id, limit=2)
        evidence.extend(refs)
        grade = r.evidence_grade or r.evidence_level or "?"
        lines.append(f"[{grade}] {r.title} ({r.event_id})")
    return {
        "status": "available",
        "display": format_event_hits(session, rows),
        "event_count": len(rows),
        "event_ids": ids,
        "lines": lines,
        "evidence_refs": evidence,
        "note": "条数为窗口内匹配事件计数，不是比例/渗透率",
    }


def countable_policy_slot(
    session: Session, rows: list[EventRow]
) -> dict[str, Any]:
    """Count policy/regulation events with 算力 keywords — defined denominator = week window."""
    hits = pick_event_rows(
        rows,
        topics={"POLICY", "REGULATION", "AI_CAPEX"},
        keywords=("算力", "智算", "数据中心", "算力中心", "人工智能"),
        event_types={"POLICY", "REGULATION", "GOVERNMENT"},
        limit=20,
    )
    if not hits:
        return hard_na(
            "cn_compute_policy_count",
            note="窗口内无匹配到算力/智算政策类事件；条数口径=事件库匹配，不编造",
        )
    return {
        "value": len(hits),
        "status": "available",
        "display": f"窗口内匹配政策/监管事件 {len(hits)} 条（事件库计数，非官方统计）",
        "field": "cn_compute_policy_count",
        "event_ids": [r.event_id for r in hits],
        "lines": event_clue_slot(session, hits[:5])["lines"],
        "note": "口径=本周事件库关键词/类型匹配条数；不是全量官方落地清单",
    }


def event_week_history(rows: list[EventRow]) -> list[dict[str, Any]]:
    """Important events keep first_seen / last_updated across the week."""
    ranked = sorted(
        rows,
        key=lambda r: (
            r.importance_score is not None,
            r.importance_score or -1.0,
            (r.evidence_grade or "E5"),
        ),
        reverse=True,
    )
    out: list[dict[str, Any]] = []
    for r in ranked[:25]:
        out.append(
            {
                "event_id": r.event_id,
                "title": r.title,
                "evidence_grade": r.evidence_grade or r.evidence_level,
                "event_status": r.event_status,
                "event_type": r.event_type,
                "importance_score": r.importance_score,
                "first_seen_at": r.first_seen_at.isoformat() if r.first_seen_at else None,
                "last_updated_at": r.last_updated_at.isoformat() if r.last_updated_at else None,
                "gpt_upgraded": bool(r.gpt_upgraded),
            }
        )
    return out


def segment_sections(
    session: Session,
    rows: list[EventRow],
    week_moves: list[str],
    *,
    week_start: date | None = None,
    week_end: date | None = None,
) -> dict[str, Any]:
    """Master §8.2–§8.6 segment weekly slots (Gap F deepened)."""

    def moves_for(*symbols: str) -> str:
        hits = [ln for ln in week_moves if any(s in ln for s in symbols)]
        return "；".join(hits) if hits else NOT_AVAILABLE_ZH

    cut_hits = pick_event_rows(
        rows,
        keywords=("砍单", "延期", "cut", "delay"),
        event_types={"CUT_ORDER", "DELAY"},
        limit=10,
    )
    # Weekly tender window; fall back to last 7 days if week bounds unknown.
    end = week_end or date.today()
    start = week_start or date.fromordinal(end.toordinal() - 6)
    tender = tender_amount_slot(
        session, start=start, end=end, field_id=FIELD_TENDER_AMOUNT
    )
    localization_events = pick_event_rows(
        rows,
        keywords=("国产替代", "导入", "验证", "国产化"),
        event_types={"CUSTOMER_VALIDATION", "PRODUCT_RELEASE", "LOCALIZATION"},
        limit=10,
    )
    return {
        "光模块&光芯片": {
            "800G/1.6T周度报价变化": hard_field_slot(
                session, FIELD_OPTICAL_800G, as_of=end
            ),
            "头部厂商长协落地情况": event_clue_slot(
                session,
                pick_event_rows(
                    rows,
                    topics={"OPTICAL_MODULE", "OPTICAL_CHIP"},
                    keywords=("长协", "光模块", "1.6t", "800g", "订单", "合同"),
                    event_types={"ORDER", "CONTRACT", "BID_WINNING"},
                ),
            ),
            "北美客户砍单/延期真实比例": ratio_na("optical_cut_order_ratio"),
            "砍单/延期事件条数": {
                "value": len(cut_hits),
                "status": "available" if cut_hits else "empty",
                "display": (
                    f"窗口内砍单/延期事件 {len(cut_hits)} 条"
                    if cut_hits
                    else "无窗口内公开砍单/延期事件（≠确认无风险）"
                ),
                "field": "optical_cut_order_event_count",
                "note": "绝对条数；不可据此推断北美客户砍单比例",
            },
            "砍单/延期事件线索": event_clue_slot(
                session,
                cut_hits,
                empty_note="无窗口内公开砍单/延期事件（≠确认无风险）",
            ),
            "熹联/珠海华芯/行业路线迭代进度": event_clue_slot(
                session,
                pick_event_rows(
                    rows, keywords=("熹联", "珠海华芯", "硅光", "cpo", "光芯片")
                ),
            ),
            "本周地缘风险影响": event_clue_slot(
                session,
                pick_event_rows(
                    rows,
                    topics={"EXPORT_CONTROL", "GEOPOLITICS"},
                    keywords=("出口管制", "制裁", "实体清单"),
                    event_types={"EXPORT_RESTRICTION", "REGULATION"},
                ),
            ),
            "相关公开标的周涨跌": moves_for(
                "300308", "300502", "002281", "cn_optical_module"
            ),
        },
        "HBM&先进封测": {
            "本周HBM价格环比": hard_field_slot(session, FIELD_HBM3E, as_of=end),
            "国内封测厂稼动率变化": hard_field_slot(
                session, FIELD_UTILIZATION, as_of=end
            ),
            "新产能落地进度": event_clue_slot(
                session,
                pick_event_rows(
                    rows,
                    topics={"HBM", "ADVANCED_PACKAGING", "CAPACITY_EXPANSION"},
                    keywords=("hbm", "封测", "扩产", "产能", "cowos"),
                    event_types={"CAPACITY_EXPANSION", "CAPACITY_RAMP"},
                ),
            ),
            "国产替代验证节点": event_clue_slot(
                session,
                pick_event_rows(
                    rows,
                    keywords=("国产替代", "验证", "导入", "hbm"),
                    event_types={"CUSTOMER_VALIDATION", "PRODUCT_RELEASE"},
                ),
            ),
        },
        "半导体设备": {
            "本周设备招标金额": tender,
            "国产替代导入比例变化": ratio_na("equipment_localization_ratio"),
            "国产替代相关事件条数": {
                "value": len(localization_events),
                "status": "available" if localization_events else "empty",
                "display": (
                    f"窗口内国产替代/导入/验证事件 {len(localization_events)} 条"
                    if localization_events
                    else "无窗口内国产替代相关事件"
                ),
                "field": "equipment_localization_event_count",
                "event_ids": [r.event_id for r in localization_events],
                "note": "绝对条数≠导入比例；比例需明确分母与统计口径",
            },
            "海外管制新增条款": event_clue_slot(
                session,
                pick_event_rows(
                    rows,
                    topics={"EXPORT_CONTROL"},
                    keywords=("出口管制", "bis", "实体清单", "export"),
                    event_types={"EXPORT_RESTRICTION", "REGULATION"},
                ),
            ),
            "公开标的周涨跌": moves_for("002371", "688981"),
        },
        "AI推理/存储算力": {
            "AI SSD本周迭代&对标数据": event_clue_slot(
                session,
                pick_event_rows(
                    rows,
                    topics={"AI_SSD", "INFERENCE_COMPUTE"},
                    keywords=("ai ssd", "寅谱", "瞬元", "推理算力"),
                ),
            ),
            "专用ASIC行业进展": event_clue_slot(
                session,
                pick_event_rows(
                    rows, topics={"ASIC"}, keywords=("asic", "推理芯片")
                ),
            ),
            "推理算力需求变化": event_clue_slot(
                session,
                pick_event_rows(
                    rows, keywords=("推理", "inference", "算力需求")
                ),
            ),
            "规格/价格硬核对比": hard_na("ai_ssd_spec_price_table"),
        },
        "机器人触觉&精密制造": {
            "行业订单周度变化": event_clue_slot(
                session,
                pick_event_rows(
                    rows,
                    topics={"ROBOTICS"},
                    keywords=("机器人", "触觉", "灵巧手", "订单"),
                    event_types={"ORDER", "CONTRACT"},
                ),
            ),
            "北美生态依赖风险更新": event_clue_slot(
                session,
                pick_event_rows(
                    rows, keywords=("北美", "依赖", "机器人", "供应链")
                ),
            ),
            "量产/良率最新数据": ratio_na("robotics_yield_rate"),
        },
        "_policy": (
            "硬核数字缺失→NOT_AVAILABLE；绝对事件条数可用；"
            "无可靠分母不写砍单/导入/良率比例。"
        ),
    }


def scenario_stress_section() -> dict[str, Any]:
    """§8.9 three scenarios — explicitly assumptions, not facts or portfolio returns."""
    return {
        "disclaimer": ASSUMPTION_TAG,
        "温和情景（地缘缓和）": {
            "tag": ASSUMPTION_TAG,
            "assumptions": ["出口管制边际缓和", "云厂商资本开支维持"],
            "qualitative_path": "高端训练链压力缓解；光模块/HBM 需求弹性改善（定性）。",
            "portfolio_return": None,
            "portfolio_return_status": "NOT_AVAILABLE",
            "note": "缺少组合权重与敞口模型，不计算组合收益率。",
        },
        "中度情景（分层切割）": {
            "tag": ASSUMPTION_TAG,
            "assumptions": ["高端训练链受限", "推理/本土算力相对韧性"],
            "qualitative_path": "北美高依赖标的承压；本土刚需闭环相对占优（框架备注）。",
            "portfolio_return": None,
            "portfolio_return_status": "NOT_AVAILABLE",
            "note": "分层切割为假设路径，非已发生事实。",
        },
        "硬切割情景（极端脱钩）": {
            "tag": ASSUMPTION_TAG,
            "assumptions": ["极端技术/贸易脱钩", "海外收入弹性大幅下降"],
            "qualitative_path": "北美高依赖收入风险上升；国产替代与政企部署底盘相对关键。",
            "portfolio_return": None,
            "portfolio_return_status": "NOT_AVAILABLE",
            "note": "极端情景压力测试；禁止当作预测或交易指令。",
        },
    }


def risk_weekly_section(
    session: Session,
    rows: list[EventRow],
    *,
    as_of: date | None = None,
    settings: Any | None = None,
    use_llm: bool = False,
) -> dict[str, Any]:
    """§8.10 — Gap E Python risk rules (reuse daily engine)."""
    from indusradar.risk_scores import build_weekly_risk_section

    day = as_of or date.today()
    return build_weekly_risk_section(
        session, rows, as_of=day, settings=settings, use_llm=use_llm
    )


def macro_weekly_section(
    *,
    dgs2: str,
    dgs10: str,
    dollar: str,
    cloud_moves: str,
    event_rows: list[EventRow],
    session: Session,
    as_of: date | None = None,
) -> dict[str, Any]:
    """§8.1 global macro — Python week moves + event clues; hard counts NOT_AVAILABLE."""
    from indusradar.risk_scores import domestic_hedge_slot_for_macro

    day = as_of or date.today()
    return {
        "海外端": {
            "美债收益率周变动": f"2Y {dgs2}；10Y {dgs10}",
            "美元指数周变动": dollar,
            "美联储表态/会议要点": format_event_hits(
                session,
                pick_event_rows(
                    event_rows,
                    topics={"MONETARY"},
                    keywords=("美联储", "fed", "fomc", "降息", "加息"),
                ),
            ),
            "英伟达&北美云厂商周度走势": cloud_moves or NOT_AVAILABLE_ZH,
            "海外AI订单情绪": format_event_hits(
                session,
                pick_event_rows(
                    event_rows,
                    topics={"AI_CAPEX"},
                    keywords=("订单", "capex", "资本开支", "云厂商"),
                    event_types={"ORDER", "CAPEX"},
                ),
            ),
        },
        "国内端": {
            "国内算力政策落地条数": countable_policy_slot(session, event_rows),
            "地方智算招标总规模": hard_na(
                "local_tender_total_amount",
                note="无独立地方智算招标金额序列；设备招标见细分赛道，不混用口径",
            ),
            "半导体大基金/国资动态": event_clue_slot(
                session,
                pick_event_rows(
                    event_rows, keywords=("大基金", "国资", "产业基金", "专项债")
                ),
            ),
            "对冲力度打分": domestic_hedge_slot_for_macro(
                session, event_rows, as_of=day
            ),
        },
    }


def empty_history_note() -> str:
    return NO_NEW
