"""Build daily report aligned to Zhao Leo Word template outline slots (Phase 5 §1–§6)."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.calendar_util import market_as_of_map
from indusradar.config_loader import load_watchlist
from indusradar.db.models import (
    MacroObservationRow,
    RawDocumentRow,
    ReportRunRow,
    SourceHealthRow,
)
from indusradar.llm.deepseek import DeepSeekClient
from indusradar.reports.daily_slots import (
    build_catalyst_section,
    build_research_quality_section,
    core_from_gpt,
    ensure_gpt_depth_for_events,
    industry_section,
    portfolio_section,
    risk_section,
)
from indusradar.reports.status import NO_EVIDENCE_JUDGMENT
from indusradar.reports.event_window import (
    classify_period_new,
    event_rows_in_window,
    events_in_window,
)
from indusradar.reports.market_core_viz import (
    DATA_SHORT,
    build_market_core_viz,
    collect_missing_from_viz,
    outline_market_core_from_viz,
)
from indusradar.reports.status import MISSING_SOFT, NO_NEW, NOT_AVAILABLE_ZH
from indusradar.schemas import DailyReport, Evidence, EvidenceLevel, Event
from indusradar.settings import Settings, get_settings

PROMPT_VERSION = "daily_outline_v9"
MISSING = MISSING_SOFT  # backward-compatible alias for soft slots

# Word-template chapter order (日报部分) — research upgrade §4–§7 keys
OUTLINE_ORDER = [
    "1_当日核心结论",
    "2_市场核心数据",
    "3_产业当日真实数据",
    "4_一级组合标的投资跟踪",
    "5_宏观环境地缘风险与组合影响",
    "6_未来催化事件与关键观察",
    "7_研究数据质量与证据完整性",
    "固定备注池",
]
# Legacy keys still accepted by render for historical report JSON
LEGACY_SECTION_ALIASES = {
    "4_一级组合标的当日跟踪": "4_一级组合标的投资跟踪",
    "5_地缘风险当日观察": "5_宏观环境地缘风险与组合影响",
    "6_明日重点催化与观察清单": "6_未来催化事件与关键观察",
    "7_数据质量与来源": "7_研究数据质量与证据完整性",
}


def build_daily_report(
    session: Session,
    trade_date: date,
    *,
    settings: Settings | None = None,
    use_llm: bool = True,
) -> DailyReport:
    """Build (or regenerate) a daily report for ``trade_date`` from stored data."""
    settings = settings or get_settings()
    outline, missing, evidence_index, events = build_outline(
        session,
        trade_date,
        settings,
        run_gpt_depth=use_llm,
    )

    soft: dict[str, Any] = {}
    model_name = None
    if use_llm and settings.llm_configured:
        try:
            soft = _llm_soft_fields(outline, events, settings)
            model_name = settings.llm_model
        except Exception as exc:  # noqa: BLE001 — soft-fail LLM
            missing.append(f"LLM soft fields failed: {exc}"[:200])
            soft = _soft_fallback(outline)
    else:
        soft = _soft_fallback(outline)
        if use_llm and not settings.llm_configured:
            missing.append("LLM key missing — soft fields heuristic")

    # Merge soft into outline without overwriting numeric / GPT-enriched / hard slots
    core = outline["1_当日核心结论"]
    if isinstance(soft.get("core"), dict):
        for k, v in soft["core"].items():
            if k not in core or k == "GPT深度分析":
                continue
            cur = core.get(k)
            gpt_locked = (
                "GPT deep" in str(cur or "")
                or "来自 GPT" in str(cur or "")
                or "GPT deep_research" in str(cur or "")
                or cur == NO_EVIDENCE_JUDGMENT
            )
            if gpt_locked:
                continue
            if k == "盘面情绪" or cur in (None, "", MISSING, NOT_AVAILABLE_ZH):
                core[k] = v
    # §6 structured catalysts from Python — never let soft LLM replace the dict
    cats = outline.get("6_未来催化事件与关键观察")
    if (
        soft.get("catalysts")
        and isinstance(soft["catalysts"], list)
        and not isinstance(cats, dict)
        and cats in ([MISSING], None, [])
    ):
        outline["6_未来催化事件与关键观察"] = soft["catalysts"]
    if soft.get("geo_notes"):
        risk = outline.get("5_宏观环境地缘风险与组合影响") or {}
        # Soft LLM may only fill empty 说明 — never touch rule score / transmission slots
        if isinstance(risk, dict) and not risk.get("说明"):
            risk["说明"] = soft["geo_notes"]
    if soft.get("primary_signals") and isinstance(soft["primary_signals"], dict):
        port = outline.get("4_一级组合标的投资跟踪") or {}
        locked_keys = {
            "分标的线索",
            "当日配置判断",
            "估值/订单/客户/产能最新变化",
            "投资逻辑状态汇总",
            "今日新增正面信号",
            "今日新增负面信号",
            "research_frame",
            "thesis_status",
            "ops",
            "portfolio_status",
            "_policy",
        }
        for k, v in soft["primary_signals"].items():
            if k in locked_keys:
                continue
            slot = port.get(k)
            empty = slot in (None, "", MISSING, NOT_AVAILABLE_ZH) or slot in (
                [MISSING],
                [NO_NEW],
                [NO_EVIDENCE_JUDGMENT],
            )
            if isinstance(slot, list) and slot and slot != [NO_EVIDENCE_JUDGMENT]:
                continue
            if empty:
                port[k] = v

    summary = soft.get("summary") or _default_summary(outline, trade_date)
    sections = {k: outline[k] for k in OUTLINE_ORDER if k in outline}
    as_of = market_as_of_map(session, trade_date)
    viz_payload = outline.pop("_market_core_viz", {})

    report = DailyReport(
        report_id=f"daily-{trade_date.isoformat()}",
        trade_date=trade_date,
        status="draft",
        title=f"indusRadar 日报 {trade_date.isoformat()}",
        summary=summary if isinstance(summary, str) else str(summary),
        market_as_of=as_of,
        sections=sections,
        market_core_viz=viz_payload,
        missing_fields=missing,
        evidence_index=evidence_index,
        generated_at=datetime.now(timezone.utc),
        model_name=model_name,
        prompt_version=PROMPT_VERSION,
    )
    session.add(
        ReportRunRow(
            report_type="daily",
            report_key=report.report_id,
            status=report.status,
            summary=report.summary,
            created_at=report.generated_at,
            error_summary="; ".join(missing) if missing else None,
        )
    )
    session.flush()
    return report


def build_outline(
    session: Session,
    trade_date: date,
    settings: Settings,
    *,
    run_gpt_depth: bool = True,
) -> tuple[dict[str, Any], list[str], list[Evidence], list[Event]]:
    missing: list[str] = []
    watchlist = load_watchlist(settings.watchlist_path)

    def macro_rows(series_id: str) -> list[MacroObservationRow]:
        return list(
            session.scalars(
                select(MacroObservationRow)
                .where(
                    MacroObservationRow.series_id == series_id,
                    MacroObservationRow.observation_date <= trade_date,
                )
                .order_by(MacroObservationRow.observation_date.desc())
            ).all()
        )

    def macro(series_id: str) -> MacroObservationRow | None:
        rows = macro_rows(series_id)
        if not rows:
            return None
        fred = [r for r in rows if r.provider == "fred_csv"]
        if fred and (trade_date - fred[0].observation_date).days <= 3:
            return fred[0]
        best = rows[0]
        same_day = [r for r in rows if r.observation_date == best.observation_date]
        for r in same_day:
            if r.provider == "fred_csv":
                return r
        return best

    market_viz = build_market_core_viz(session, trade_date, settings=settings)
    missing.extend(collect_missing_from_viz(market_viz))
    dgs2 = macro("DGS2")
    dgs10 = macro("DGS10")
    dollar = macro("DTWEXBGS")

    window_start = trade_date - timedelta(days=3)
    event_rows = event_rows_in_window(session, window_start, trade_date, limit=40)
    events = events_in_window(session, window_start, trade_date, limit=40)
    period_new, ongoing = classify_period_new(events, trade_date)
    evidence_index: list[Evidence] = []
    for e in events:
        evidence_index.extend(e.evidence)

    entities = [e for e in watchlist.entities if e.enabled]
    investor_notes = [n.get("text") or n.get("id") for n in (watchlist.investor_notes or [])]

    industry = industry_section(session, event_rows, as_of=trade_date)
    portfolio = portfolio_section(
        session,
        event_rows,
        entities=entities,
        period_new=period_new,
        ongoing=ongoing,
    )
    risk = risk_section(
        session,
        event_rows,
        as_of=trade_date,
        settings=settings,
        use_llm=run_gpt_depth,
        entities=entities,
    )
    catalysts = build_catalyst_section(
        session,
        event_rows,
        as_of=trade_date,
        entity_names=[e.name for e in entities],
    )

    # Gap C: selective GPT depth for high E/I window events → §1 conclusions
    gpt_depth_tally: dict[str, int] = {}
    if run_gpt_depth:
        gpt_depth_tally = ensure_gpt_depth_for_events(
            session, event_rows, settings=settings
        )
        if gpt_depth_tally.get("not_configured"):
            missing.append("GPT depth: LLM key missing — high E/I events soft-skipped")
        if gpt_depth_tally.get("skipped"):
            missing.append(
                f"GPT depth skipped (no evidence / below gate): {gpt_depth_tally['skipped']}"
            )

    # Count hard NOT_AVAILABLE for missing_fields transparency
    for segment, slots in industry.items():
        if segment.startswith("_"):
            continue
        if not isinstance(slots, dict):
            continue
        for fname, fval in slots.items():
            if isinstance(fval, dict) and fval.get("status") == "NOT_AVAILABLE":
                missing.append(f"industry:{segment}:{fname}")

    core_seed: dict[str, Any] = {
        "盘面情绪": MISSING,
        "核心驱动": MISSING,
        "当日最大超预期点": MISSING,
        "当日最大利空点": MISSING,
        "GPT深度分析": [],
        "交易日": trade_date.isoformat(),
    }
    gpt_core = core_from_gpt(session, event_rows)
    for k, v in gpt_core.items():
        if k in core_seed or k == "GPT深度分析":
            core_seed[k] = v

    quality = build_research_quality_section(
        session,
        as_of=trade_date,
        event_rows=event_rows,
        industry=industry,
        missing=list(missing),
        market_as_of=market_as_of_map(session, trade_date),
        price_basis="CN share_unadj; US yfinance auto_adjust=False (unadjusted)",
        macro_providers=list(
            {
                *([dgs2.provider] if dgs2 else []),
                *([dgs10.provider] if dgs10 else []),
                *([dollar.provider] if dollar else []),
            }
        ),
        source_health_lines=_source_health_lines(session),
        gpt_depth_tally=gpt_depth_tally,
        entities_enabled=len(entities),
        entities_expected=len(entities),
    )

    outline: dict[str, Any] = {
        "1_当日核心结论": core_seed,
        "2_市场核心数据": outline_market_core_from_viz(market_viz),
        "3_产业当日真实数据": industry,
        "4_一级组合标的投资跟踪": portfolio,
        "5_宏观环境地缘风险与组合影响": risk,
        "6_未来催化事件与关键观察": catalysts,
        "7_研究数据质量与证据完整性": quality,
        "固定备注池": {
            "source": "user_supplied_framework",
            "disclaimer": "研究框架备注（用户提供，未独立验证）",
            "notes": investor_notes,
        },
    }

    sent = market_viz["regions"]["AI算力板块情绪"]
    if sent.get("status") == "ok":
        level = sent.get("level")
        if level == "强":
            outline["1_当日核心结论"]["盘面情绪"] = "偏多（启发式，待审核）"
        elif level == "弱":
            outline["1_当日核心结论"]["盘面情绪"] = "偏空（启发式，待审核）"
        else:
            outline["1_当日核心结论"]["盘面情绪"] = "中性（启发式，待审核）"

    outline["_market_core_viz"] = {
        "trade_date": market_viz["trade_date"],
        "regions": market_viz["regions"],
    }

    if not session.scalar(select(RawDocumentRow).where(RawDocumentRow.is_mock.is_(False)).limit(1)):
        missing.append("news documents")

    return outline, missing, evidence_index, events


def _source_health_lines(session: Session) -> list[str]:
    rows = session.scalars(select(SourceHealthRow).order_by(SourceHealthRow.source_id)).all()
    if not rows:
        return ["暂无采集健康记录（先运行 indusradar collect）"]
    lines = []
    for r in rows:
        status = "ok" if r.ok else "FAIL"
        err = f" | {r.error}" if r.error else ""
        lines.append(
            f"{r.source_id}: {status} n={r.item_count} http={r.http_status} "
            f"checked={r.checked_at.isoformat()}{err}"
        )
    return lines


def _default_summary(outline: dict[str, Any], trade_date: date) -> str:
    mkt = outline["2_市场核心数据"]
    global_core = mkt.get("全球市场与核心标的") or {}
    sentiment = mkt.get("AI算力板块情绪", DATA_SHORT)
    return (
        f"{trade_date.isoformat()} 草稿：纳指 {global_core.get('纳指', DATA_SHORT)}；"
        f"NVDA {global_core.get('英伟达', DATA_SHORT)}；情绪 {sentiment}。"
    )


def _soft_fallback(outline: dict[str, Any]) -> dict[str, Any]:
    return {
        "summary": _default_summary(
            outline, date.fromisoformat(outline["1_当日核心结论"]["交易日"])
        ),
        "core": {
            "核心驱动": "流动性/地缘/订单/政策/财报 — 待人工根据证据选择；无充分证据不判定。",
            "当日最大超预期点": NO_EVIDENCE_JUDGMENT,
            "当日最大利空点": NO_EVIDENCE_JUDGMENT,
        },
        "catalysts": None,  # never replace structured §6 dict
        "geo_notes": (
            "风险分由 Python 规则评分（有证据才出 0–10，非真实概率）；"
            "软性说明仅补充上下文，不得改写 score / transmission / exposure。"
        ),
        "primary_signals": {},
    }


def _llm_soft_fields(
    outline: dict[str, Any],
    events: list[Event],
    settings: Settings,
) -> dict[str, Any]:
    payload = {
        "outline_numeric": outline["2_市场核心数据"],
        "events": [
            {
                "event_id": e.event_id,
                "title": e.title,
                "summary": e.summary,
                "evidence_level": e.evidence_level.value,
            }
            for e in events[:20]
        ],
        "rules": [
            "不得编造或改写任何价格/涨跌幅/宏观数值",
            "产业硬核无证据则写 NOT_AVAILABLE / 数据不足",
            "不做买卖指令；配置判断仅待审核观察",
            "不得编造或改写地缘/宏观风险 0-10 分数（由 Python 规则输出）",
        ],
    }
    user = (
        "根据 verified JSON，只返回软性字段 JSON："
        '{"summary":str,"core":{"盘面情绪":str,"核心驱动":str,"当日最大超预期点":str,"当日最大利空点":str},'
        '"catalysts":[str,str,str],"geo_notes":str,'
        '"primary_signals":{"今日新增正面信号":str,"今日新增负面信号":str}}。\n'
        f"{json.dumps(payload, ensure_ascii=False)}"
    )
    client = DeepSeekClient(settings)
    return client.generate_json(
        system_prompt="你是 indusRadar 日报编辑。数字已给定，只写可审核的定性文字。",
        user_prompt=user,
    ).parsed
