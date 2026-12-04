"""Weekly report aligned to Word template weekly chapters — human slots, no invented returns."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.config_loader import load_watchlist
from indusradar.db.models import DailyMetricRow, MacroObservationRow, ReportRunRow
from indusradar.llm.deepseek import DeepSeekClient
from indusradar.reports.daily import MISSING, NO_NEW
from indusradar.reports.event_window import events_in_window
from indusradar.schemas import Evidence, WeeklyReport
from indusradar.settings import Settings, get_settings

PROMPT_VERSION = "weekly_outline_v3"

OUTLINE_ORDER = [
    "1_本周一句话定量总结",
    "2_全局宏观数据",
    "3_细分赛道周度量化数据",
    "4_二级标的周度跟踪",
    "5_一级组合周度优先级",
    "6_三大情景压力测试",
    "7_本周风险量化汇总",
    "8_下周实操动作",
    "9_周度产业认知迭代",
    "固定备注池",
]


def week_id_for(day: date) -> str:
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def week_range(week_id: str) -> tuple[date, date]:
    year_s, w_s = week_id.split("-W")
    year, week = int(year_s), int(w_s)
    start = date.fromisocalendar(year, week, 1)
    end = start + timedelta(days=6)
    return start, end


def build_weekly_report(
    session: Session,
    week_id: str,
    *,
    settings: Settings | None = None,
    use_llm: bool = True,
) -> WeeklyReport:
    settings = settings or get_settings()
    start, end = week_range(week_id)
    watchlist = load_watchlist(settings.watchlist_path)

    metrics = session.scalars(
        select(DailyMetricRow).where(
            DailyMetricRow.trade_date >= start,
            DailyMetricRow.trade_date <= end,
        )
    ).all()
    events = events_in_window(session, start, end, limit=80)

    by_sym: dict[tuple[str, str], list[DailyMetricRow]] = {}
    for m in metrics:
        by_sym.setdefault((m.symbol, m.market), []).append(m)

    week_move_lines: list[str] = []
    week_moves_raw: list[dict[str, Any]] = []
    for (symbol, market), rows in sorted(by_sym.items()):
        rows = sorted(rows, key=lambda r: r.trade_date)
        if not rows or rows[0].close is None or rows[-1].close is None or not rows[0].close:
            continue
        pct = round((rows[-1].close - rows[0].close) / rows[0].close * 100, 4)
        week_moves_raw.append(
            {
                "symbol": symbol,
                "market": market,
                "from": rows[0].trade_date.isoformat(),
                "to": rows[-1].trade_date.isoformat(),
                "pct_week": pct,
                "provider": rows[-1].provider,
            }
        )
        week_move_lines.append(
            f"{symbol} ({market}) {rows[0].trade_date}→{rows[-1].trade_date}: "
            f"{pct:+.2f}% | {rows[-1].provider}"
        )

    missing: list[str] = []
    if not week_move_lines:
        missing.append("weekly market moves")
    if not events:
        missing.append("events")

    def macro_change(series_id: str) -> str:
        rows = session.scalars(
            select(MacroObservationRow)
            .where(
                MacroObservationRow.series_id == series_id,
                MacroObservationRow.observation_date >= start - timedelta(days=7),
                MacroObservationRow.observation_date <= end,
            )
            .order_by(MacroObservationRow.observation_date.asc())
        ).all()
        if not rows:
            return MISSING
        # Prefer fred_csv within same dates
        by_day: dict[date, MacroObservationRow] = {}
        for r in rows:
            prev = by_day.get(r.observation_date)
            if prev is None or (r.provider == "fred_csv" and prev.provider != "fred_csv"):
                by_day[r.observation_date] = r
        ordered = [by_day[d] for d in sorted(by_day)]
        if len(ordered) < 2:
            last = ordered[-1]
            note = f" | {last.notes}" if last.notes else ""
            return (
                f"{last.value} {last.unit} (仅单点 asof={last.observation_date} | "
                f"{last.provider}{note})"
            )
        first, last = ordered[0], ordered[-1]
        delta = last.value - first.value
        note = f" | {last.notes}" if last.notes else ""
        return (
            f"{first.value}→{last.value} ({delta:+.4g}) {last.unit} | "
            f"{first.observation_date}→{last.observation_date} | {last.provider}{note}"
        )

    key_syms = [
        "nasdaq_composite",
        "sox",
        "us_semi_etf_smh",
        "NVDA",
        "cn_semiconductor",
        "cn_optical_module",
    ]
    key_lines = [ln for ln in week_move_lines if any(s in ln for s in key_syms)]

    outline: dict[str, Any] = {
        "1_本周一句话定量总结": {
            "本周赛道核心趋势（量化）": (
                "；".join(key_lines[:6]) if key_lines else MISSING
            ),
            "本周最大预期差": MISSING,
            "本周资金行为": MISSING,
        },
        "2_全局宏观数据": {
            "海外端": {
                "美债收益率周变动": f"2Y {macro_change('DGS2')}；10Y {macro_change('DGS10')}",
                "美元指数周变动": macro_change("DTWEXBGS"),
                "美联储表态/会议要点": MISSING,
                "英伟达&北美云厂商周度走势": (
                    "；".join(ln for ln in week_move_lines if any(
                        s in ln for s in ("NVDA", "MSFT", "AMZN", "GOOGL", "META")
                    ))
                    or MISSING
                ),
                "海外AI订单情绪": MISSING,
            },
            "国内端": {
                "国内算力政策落地条数": MISSING,
                "地方智算招标总规模": MISSING,
                "半导体大基金/国资动态": MISSING,
                "对冲力度打分": "无统一模型，不做0–10伪精确打分",
            },
        },
        "3_细分赛道周度量化数据": {
            "光模块&光芯片": {
                "800G/1.6T周度报价变化": MISSING,
                "头部厂商长协落地情况": MISSING,
                "北美客户砍单/延期真实比例": MISSING,
                "熹联/珠海华芯/行业路线迭代进度": MISSING,
                "本周地缘风险影响": MISSING,
                "相关公开标的周涨跌": (
                    "；".join(ln for ln in week_move_lines if any(
                        s in ln for s in ("300308", "300502", "002281", "cn_optical_module")
                    ))
                    or MISSING
                ),
            },
            "HBM&先进封测": {
                "本周HBM价格环比": MISSING,
                "国内封测厂稼动率变化": MISSING,
                "新产能落地进度": MISSING,
                "国产替代验证节点": MISSING,
            },
            "半导体设备": {
                "本周设备招标金额": MISSING,
                "国产替代导入比例变化": MISSING,
                "海外管制新增条款": MISSING,
                "公开标的周涨跌": (
                    "；".join(ln for ln in week_move_lines if "002371" in ln or "688981" in ln)
                    or MISSING
                ),
            },
            "AI推理/存储算力": {
                "AI SSD本周迭代&对标数据": MISSING,
                "专用ASIC行业进展": MISSING,
                "推理算力需求变化": MISSING,
            },
            "机器人触觉&精密制造": {
                "行业订单周度变化": MISSING,
                "北美生态依赖风险更新": MISSING,
                "量产/良率最新数据": MISSING,
            },
        },
        "4_二级标的周度跟踪": {
            "涨跌幅清单": week_move_lines or [MISSING],
            "催化/利空": [
                f"[{e.evidence_level.value}] {e.title} ({e.event_id})" for e in events[:8]
            ]
            or [NO_NEW],
            "本周事件数": len(events),
            "下周支撑压力位": MISSING,
            "配置评级": "仅待人工审核，不自动评级",
        },
        "5_一级组合周度优先级": {
            "原则": "现金底盘＞战略卡位＞博弈观察＞延后观望（用户框架，未独立验证）",
            "本周优先配置池": MISSING,
            "本周中性观察池": [e.name for e in watchlist.entities if e.enabled] or MISSING,
            "本周延后配置池": MISSING,
            "说明": "一级私营观察池为 news_only；无可靠公开数据不编造订单/稼动率。",
        },
        "6_三大情景压力测试": {
            "温和情景（地缘缓和）": "定性：缺少组合权重，不计算组合收益率。",
            "中度情景（分层切割）": "定性：高端训练链承压、推理/本土算力相对韧性（框架备注）。",
            "硬切割情景（极端脱钩）": "定性：北美高依赖收入弹性风险上升；不做伪精确敞口测算。",
        },
        "7_本周风险量化汇总": {
            "流动性风险": MISSING + "（无0–10模型）",
            "海外订单风险": MISSING + "（无0–10模型）",
            "国产替代进度不及预期风险": MISSING + "（无0–10模型）",
            "一级募资冷却风险": MISSING + "（无0–10模型）",
        },
        "8_下周实操动作": {
            "重点尽调标的": MISSING,
            "重点拿额度标的": MISSING,
            "需要降仓/观望标的": "仅待人工审核，不自动形成交易指令",
            "重点跟踪催化事件": [
                f"{e.title} ({e.event_id})" for e in events[:5]
            ]
            or [MISSING],
        },
        "9_周度产业认知迭代": {
            "相对上周变化": MISSING,
            "逻辑修正": MISSING,
            "误区修正": MISSING,
            "新产业真相": MISSING,
        },
        "固定备注池": {
            "source": "user_supplied_framework",
            "disclaimer": "研究框架备注（用户提供，未独立验证）",
            "notes": [n.get("text") or n.get("id") for n in (watchlist.investor_notes or [])],
        },
    }

    soft: dict[str, Any] = {}
    model_name = None
    if use_llm and settings.llm_configured:
        try:
            soft = _llm_soft(outline, week_moves_raw, events, settings)
            model_name = settings.llm_model
        except Exception as exc:  # noqa: BLE001
            missing.append(f"LLM soft fields failed: {str(exc)[:160]}")
    else:
        if use_llm and not settings.llm_configured:
            missing.append("LLM key missing — deterministic weekly draft")

    if soft.get("summary"):
        summary = soft["summary"]
    else:
        summary = (
            f"{week_id} 周报草稿：{len(week_move_lines)} 个标的周变化，{len(events)} 条事件。"
        )
    if soft.get("expected_gap"):
        outline["1_本周一句话定量总结"]["本周最大预期差"] = soft["expected_gap"]
    if soft.get("fund_behavior"):
        outline["1_本周一句话定量总结"]["本周资金行为"] = soft["fund_behavior"]
    if soft.get("cognition"):
        outline["9_周度产业认知迭代"].update(soft["cognition"])

    evidence_index: list[Evidence] = []
    for e in events:
        evidence_index.extend(e.evidence)

    sections = {k: outline[k] for k in OUTLINE_ORDER if k in outline}
    report = WeeklyReport(
        report_id=f"weekly-{week_id}",
        week_id=week_id,
        status="draft",
        title=f"indusRadar 周报 {week_id}",
        summary=summary if isinstance(summary, str) else str(summary),
        sections=sections,
        missing_fields=missing,
        evidence_index=evidence_index,
        generated_at=datetime.now(timezone.utc),
        model_name=model_name,
        prompt_version=PROMPT_VERSION,
    )
    session.add(
        ReportRunRow(
            report_type="weekly",
            report_key=report.report_id,
            status=report.status,
            summary=report.summary,
            created_at=report.generated_at,
            error_summary="; ".join(missing) if missing else None,
        )
    )
    session.flush()
    return report


def _llm_soft(
    outline: dict[str, Any],
    week_moves: list[dict[str, Any]],
    events: list,
    settings: Settings,
) -> dict[str, Any]:
    del outline  # numeric outline already fixed; LLM only soft narrative
    payload = {
        "week_moves": week_moves[:40],
        "events": [
            {
                "event_id": e.event_id,
                "title": e.title,
                "evidence_level": e.evidence_level.value,
                "direction": e.direction,
            }
            for e in events[:20]
        ],
    }
    user = (
        "只返回软性 JSON："
        '{"summary":str,"expected_gap":str,"fund_behavior":str,'
        '"cognition":{"相对上周变化":str,"逻辑修正":str,"误区修正":str,"新产业真相":str}}。'
        "禁止编造收益率/仓位；缺数据写暂无可靠公开数据。\n"
        f"{json.dumps(payload, ensure_ascii=False)}"
    )
    client = DeepSeekClient(settings)
    return client.generate_json(
        system_prompt="你是 indusRadar 周报编辑。",
        user_prompt=user,
    ).parsed
