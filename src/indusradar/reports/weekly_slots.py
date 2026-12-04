"""Phase 6 weekly outline helpers — segment §8 slots, scenarios as假设, event history."""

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
from indusradar.reports.daily_slots import format_event_hits, pick_event_rows
from indusradar.reports.status import MISSING_SOFT, NO_NEW, NOT_AVAILABLE_ZH

# Master §8.9 — all scenario stress must carry this tag.
ASSUMPTION_TAG = "【假设推演｜非事实｜非收益预测】"


def hard_na(field: str) -> dict[str, Any]:
    return {
        "value": None,
        "status": "NOT_AVAILABLE",
        "display": NOT_AVAILABLE_ZH,
        "field": field,
        "note": "周报复用已有数据；无结构化源不编造",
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
    """Master §8.2–§8.6 segment weekly slots."""

    def moves_for(*symbols: str) -> str:
        hits = [ln for ln in week_moves if any(s in ln for s in symbols)]
        return "；".join(hits) if hits else NOT_AVAILABLE_ZH

    cut_hits = pick_event_rows(
        rows,
        keywords=("砍单", "延期", "cut", "delay"),
        event_types={"CUT_ORDER", "DELAY"},
    )
    # Weekly tender window; fall back to last 7 days if week bounds unknown.
    end = week_end or date.today()
    start = week_start or date.fromordinal(end.toordinal() - 6)
    tender = tender_amount_slot(
        session, start=start, end=end, field_id=FIELD_TENDER_AMOUNT
    )
    return {
        "光模块&光芯片": {
            "800G/1.6T周度报价变化": hard_field_slot(
                session, FIELD_OPTICAL_800G, as_of=end
            ),
            "头部厂商长协落地情况": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"OPTICAL_MODULE", "OPTICAL_CHIP"},
                    keywords=("长协", "光模块", "1.6t", "800g", "订单", "合同"),
                    event_types={"ORDER", "CONTRACT", "BID_WINNING"},
                ),
            ),
            "北美客户砍单/延期真实比例": hard_na("optical_cut_order_ratio"),
            "砍单/延期事件线索": (
                format_event_hits(session, cut_hits)
                if cut_hits
                else "无窗口内公开砍单/延期事件（≠确认无风险）"
            ),
            "熹联/珠海华芯/行业路线迭代进度": format_event_hits(
                session,
                pick_event_rows(rows, keywords=("熹联", "珠海华芯", "硅光", "cpo", "光芯片")),
            ),
            "本周地缘风险影响": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"EXPORT_CONTROL", "GEOPOLITICS"},
                    keywords=("出口管制", "制裁", "实体清单"),
                    event_types={"EXPORT_RESTRICTION", "REGULATION"},
                ),
            ),
            "相关公开标的周涨跌": moves_for("300308", "300502", "002281", "cn_optical_module"),
        },
        "HBM&先进封测": {
            "本周HBM价格环比": hard_field_slot(session, FIELD_HBM3E, as_of=end),
            "国内封测厂稼动率变化": hard_field_slot(
                session, FIELD_UTILIZATION, as_of=end
            ),
            "新产能落地进度": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"HBM", "ADVANCED_PACKAGING", "CAPACITY_EXPANSION"},
                    keywords=("hbm", "封测", "扩产", "产能", "cowos"),
                    event_types={"CAPACITY_EXPANSION", "CAPACITY_RAMP"},
                ),
            ),
            "国产替代验证节点": format_event_hits(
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
            "国产替代导入比例变化": hard_na("equipment_localization_ratio"),
            "海外管制新增条款": format_event_hits(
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
            "AI SSD本周迭代&对标数据": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"AI_SSD", "INFERENCE_COMPUTE"},
                    keywords=("ai ssd", "寅谱", "瞬元", "推理算力"),
                ),
            ),
            "专用ASIC行业进展": format_event_hits(
                session,
                pick_event_rows(rows, topics={"ASIC"}, keywords=("asic", "推理芯片")),
            ),
            "推理算力需求变化": format_event_hits(
                session,
                pick_event_rows(rows, keywords=("推理", "inference", "算力需求")),
            ),
            "规格/价格硬核对比": hard_na("ai_ssd_spec_price_table"),
        },
        "机器人触觉&精密制造": {
            "行业订单周度变化": format_event_hits(
                session,
                pick_event_rows(
                    rows,
                    topics={"ROBOTICS"},
                    keywords=("机器人", "触觉", "灵巧手", "订单"),
                    event_types={"ORDER", "CONTRACT"},
                ),
            ),
            "北美生态依赖风险更新": format_event_hits(
                session,
                pick_event_rows(rows, keywords=("北美", "依赖", "机器人", "供应链")),
            ),
            "量产/良率最新数据": hard_na("robotics_yield_rate"),
        },
        "_policy": "硬核数字缺失→NOT_AVAILABLE；事件线索可附 evidence，不得填伪比例。",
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


def risk_weekly_section(session: Session, rows: list[EventRow]) -> dict[str, Any]:
    """§8.10 — evidence-linked notes; no invented 0–10 scores."""
    def slot(label: str, hits: list[EventRow]) -> dict[str, Any]:
        if not hits:
            return {
                "score": None,
                "score_status": "NOT_AVAILABLE",
                "display": f"{MISSING_SOFT}（无0–10模型）",
                "events": [],
            }
        return {
            "score": None,
            "score_status": "NOT_SCORED",
            "display": format_event_hits(session, hits),
            "events": [h.event_id for h in hits],
            "note": f"{label}：有线索但未启用量化评分公式",
        }

    return {
        "流动性风险": slot(
            "流动性",
            pick_event_rows(rows, topics={"MONETARY", "MACRO"}, keywords=("流动性", "美联储", "fed")),
        ),
        "海外订单风险": slot(
            "海外订单",
            pick_event_rows(
                rows,
                keywords=("砍单", "订单", "延期", "cut"),
                event_types={"CUT_ORDER", "DELAY", "ORDER"},
            ),
        ),
        "国产替代进度不及预期风险": slot(
            "国产替代",
            pick_event_rows(rows, keywords=("国产替代", "验证不及", "导入延期")),
        ),
        "一级募资冷却风险": {
            "score": None,
            "score_status": "NOT_AVAILABLE",
            "display": NOT_AVAILABLE_ZH,
            "note": "无一级募资结构化数据源",
        },
    }


def macro_weekly_section(
    *,
    dgs2: str,
    dgs10: str,
    dollar: str,
    cloud_moves: str,
    event_rows: list[EventRow],
    session: Session,
) -> dict[str, Any]:
    """§8.1 global macro — Python week moves + event clues; hard counts NOT_AVAILABLE."""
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
            "国内算力政策落地条数": hard_na("cn_compute_policy_count"),
            "地方智算招标总规模": hard_na("local_tender_total_amount"),
            "半导体大基金/国资动态": format_event_hits(
                session,
                pick_event_rows(event_rows, keywords=("大基金", "国资", "产业基金", "专项债")),
            ),
            "对冲力度打分": {
                "score": None,
                "score_status": "NOT_AVAILABLE",
                "display": "无统一模型，不做0–10伪精确打分",
            },
        },
    }


def empty_history_note() -> str:
    return NO_NEW
