"""Weekly report — reuses daily metrics/events/theses (Phase 6 / master §8). No re-collect."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.config_loader import load_watchlist
from indusradar.db.models import DailyMetricRow, MacroObservationRow, ReportRunRow
from indusradar.llm.deepseek import DeepSeekClient
from indusradar.reports.event_window import event_rows_in_window, events_in_window
from indusradar.reports.status import MISSING_SOFT, NO_NEW, NOT_AVAILABLE_ZH
from indusradar.reports.weekly_slots import (
    ASSUMPTION_TAG,
    event_week_history,
    macro_weekly_section,
    risk_weekly_section,
    scenario_stress_section,
    segment_sections,
)
from indusradar.schemas import Evidence, WeeklyReport
from indusradar.settings import Settings, get_settings
from indusradar.theses import (
    build_cognition_iteration,
    list_theses,
    review_theses_for_week,
)

PROMPT_VERSION = "weekly_outline_v6"
MISSING = MISSING_SOFT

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
    "研究假设复核",
    "本周重要事件历史",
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
    """Build weekly report from stored metrics/events/theses — never re-collects market bars."""
    settings = settings or get_settings()
    start, end = week_range(week_id)
    watchlist = load_watchlist(settings.watchlist_path)

    metrics = session.scalars(
        select(DailyMetricRow).where(
            DailyMetricRow.trade_date >= start,
            DailyMetricRow.trade_date <= end,
        )
    ).all()
    event_rows = event_rows_in_window(session, start, end, limit=80)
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
                "n_days": len(rows),
            }
        )
        week_move_lines.append(
            f"{symbol} ({market}) {rows[0].trade_date}→{rows[-1].trade_date}: "
            f"{pct:+.2f}% | {rows[-1].provider} | n={len(rows)}"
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
            return NOT_AVAILABLE_ZH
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
    cloud_moves = "；".join(
        ln
        for ln in week_move_lines
        if any(s in ln for s in ("NVDA", "MSFT", "AMZN", "GOOGL", "META"))
    )

    # Thesis registry update (soft-fail without LLM)
    thesis_reviews = review_theses_for_week(
        session, week_id, event_rows, settings=settings, use_llm=use_llm
    )
    history = event_week_history(event_rows)
    segments = segment_sections(
        session, event_rows, week_move_lines, week_start=start, week_end=end
    )

    # Track hard NOT_AVAILABLE for transparency
    for seg_name, slots in segments.items():
        if str(seg_name).startswith("_") or not isinstance(slots, dict):
            continue
        for fname, fval in slots.items():
            if isinstance(fval, dict) and fval.get("status") == "NOT_AVAILABLE":
                missing.append(f"weekly:{seg_name}:{fname}")

    outline: dict[str, Any] = {
        "1_本周一句话定量总结": {
            "本周赛道核心趋势（量化）": ("；".join(key_lines[:6]) if key_lines else NOT_AVAILABLE_ZH),
            "本周最大预期差": MISSING,
            "本周资金行为": MISSING,
            "reuse_note": "周变化由已存 daily_metrics 首末收盘计算；未重新采集行情。",
        },
        "2_全局宏观数据": macro_weekly_section(
            dgs2=macro_change("DGS2"),
            dgs10=macro_change("DGS10"),
            dollar=macro_change("DTWEXBGS"),
            cloud_moves=cloud_moves,
            event_rows=event_rows,
            session=session,
            as_of=end,
        ),
        "3_细分赛道周度量化数据": segments,
        "4_二级标的周度跟踪": {
            "涨跌幅清单": week_move_lines or [NOT_AVAILABLE_ZH],
            "催化/利空": [
                f"[{e.evidence_level.value}] {e.title} ({e.event_id})" for e in events[:8]
            ]
            or [NO_NEW],
            "本周事件数": len(events),
            "下周支撑压力位": {
                "value": None,
                "status": "NOT_AVAILABLE",
                "display": NOT_AVAILABLE_ZH,
                "note": "无独立技术指标算法，禁止 GPT 凭空生成价位",
            },
            "配置评级": "仅待人工审核，不自动评级",
        },
        "5_一级组合周度优先级": {
            "原则": "现金底盘＞战略卡位＞博弈观察＞延后观望（用户框架假设，未独立验证）",
            "本周优先配置池": NOT_AVAILABLE_ZH,
            "本周中性观察池": [e.name for e in watchlist.entities if e.enabled]
            or NOT_AVAILABLE_ZH,
            "本周延后配置池": NOT_AVAILABLE_ZH,
            "说明": "一级私营观察池为 news_only；人工确认最终配置；无可靠公开数据不编造。",
        },
        "6_三大情景压力测试": scenario_stress_section(),
        "7_本周风险量化汇总": risk_weekly_section(
            session,
            event_rows,
            as_of=end,
            settings=settings,
            use_llm=use_llm,
        ),
        "8_下周实操动作": {
            "重点尽调标的": NOT_AVAILABLE_ZH,
            "重点拿额度标的": NOT_AVAILABLE_ZH,
            "需要降仓/观望标的": "仅待人工审核，不自动形成交易指令",
            "重点跟踪催化事件": [f"{e.title} ({e.event_id})" for e in events[:5]]
            or [NOT_AVAILABLE_ZH],
        },
        "9_周度产业认知迭代": build_cognition_iteration(
            thesis_reviews,
            event_rows,
            history_event_ids=[h["event_id"] for h in history[:8]],
        ),
        "研究假设复核": {
            "disclaimer": "研究假设可被证伪；备注池内容不是事实；CONFIRMED≠已证实事实",
            "reviews": thesis_reviews,
            "registry_count": len(list_theses(session)),
            "allowed_statuses": sorted(
                ["CONFIRMED", "WEAKENED", "INVALIDATED", "UNCHANGED", "NEEDS_REVIEW"]
            ),
        },
        "本周重要事件历史": {
            "note": "复用事件库 first_seen_at / last_updated_at，保留周内演变",
            "events": history or [{"display": NO_NEW}],
        },
        "固定备注池": {
            "source": "research_thesis_registry",
            "disclaimer": "已迁移为研究假设登记；不得当作已证实事实写入结论",
            "notes": [n.get("text") or n.get("id") for n in (watchlist.investor_notes or [])],
            "assumption_tag": ASSUMPTION_TAG,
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
            f"{week_id} 周报草稿：{len(week_move_lines)} 个标的周变化，"
            f"{len(events)} 条事件，{len(thesis_reviews)} 条假设复核。"
            f" {ASSUMPTION_TAG}"
        )
    if soft.get("expected_gap"):
        outline["1_本周一句话定量总结"]["本周最大预期差"] = soft["expected_gap"]
    if soft.get("fund_behavior"):
        outline["1_本周一句话定量总结"]["本周资金行为"] = soft["fund_behavior"]
    if soft.get("cognition") and isinstance(soft["cognition"], dict):
        # Gap F: lock structured thesis-derived cognition slots
        locked = {
            "thesis_status_counts",
            "linked_event_ids",
            "disclaimer",
            "_source",
            "仍待验证",
        }
        cog = outline["9_周度产业认知迭代"]
        for k, v in soft["cognition"].items():
            if k in locked:
                continue
            # Only fill soft narrative when deterministic slot is still soft-missing
            cur = cog.get(k)
            if cur in (None, "", MISSING) or (
                isinstance(cur, str) and cur.startswith("本周研究假设相对上周无状态")
            ):
                cog[k] = v
            elif isinstance(cur, str) and "暂无可靠公开数据" in cur and v:
                cog[k] = v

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
    del outline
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
        "rules": [
            "禁止编造收益率/仓位/支撑压力位",
            "缺数据写 NOT_AVAILABLE / 暂无可靠公开数据",
            "情景与假设不得写成事实",
        ],
    }
    user = (
        "只返回软性 JSON："
        '{"summary":str,"expected_gap":str,"fund_behavior":str,'
        '"cognition":{"相对上周变化":str,"逻辑修正":str,"误区修正":str,"新产业真相":str}}。\n'
        f"{json.dumps(payload, ensure_ascii=False)}"
    )
    client = DeepSeekClient(settings)
    return client.generate_json(
        system_prompt="你是 indusRadar 周报编辑。数字已给定；假设须标明非事实。",
        user_prompt=user,
    ).parsed
