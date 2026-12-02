"""Build daily report JSON from DB metrics/events — LLM prose only; numbers from DB."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import (
    DailyMetricRow,
    EventRow,
    MacroObservationRow,
    RawDocumentRow,
    ReportRunRow,
)
from indusradar.llm.deepseek import DeepSeekClient
from indusradar.quality import allow_as_fact
from indusradar.schemas import DailyReport, Evidence, EvidenceLevel, Event
from indusradar.settings import REPO_ROOT, Settings, get_settings

PROMPT_VERSION = "daily_report_v1"


def build_daily_report(
    session: Session,
    trade_date: date,
    *,
    settings: Settings | None = None,
    use_llm: bool = True,
) -> DailyReport:
    settings = settings or get_settings()
    metrics = session.scalars(
        select(DailyMetricRow).where(DailyMetricRow.trade_date == trade_date)
    ).all()
    macros = session.scalars(
        select(MacroObservationRow)
        .where(MacroObservationRow.observation_date <= trade_date)
        .order_by(MacroObservationRow.observation_date.desc())
        .limit(20)
    ).all()
    # latest per series
    macro_latest: dict[str, MacroObservationRow] = {}
    for m in macros:
        macro_latest.setdefault(m.series_id, m)

    events_rows = session.scalars(
        select(EventRow).order_by(EventRow.created_at.desc()).limit(30)
    ).all()
    events = [_row_to_event(r) for r in events_rows]
    news_n = session.scalar(
        select(RawDocumentRow).where(RawDocumentRow.is_mock.is_(False)).limit(1)
    )

    missing: list[str] = []
    us_metrics = [m for m in metrics if m.market == "US"]
    cn_metrics = [m for m in metrics if m.market == "CN"]
    if not us_metrics:
        missing.append("US equities metrics")
    if not cn_metrics:
        missing.append("CN equities metrics")
    if "DGS10" not in macro_latest:
        missing.append("FRED DGS10")
    if not events:
        missing.append("structured events")
    if news_n is None:
        missing.append("news documents")

    verified = {
        "trade_date": trade_date.isoformat(),
        "markets": {
            "US": [
                {
                    "symbol": m.symbol,
                    "close": m.close,
                    "pct_change_1d": m.pct_change_1d,
                    "pct_change_5d": m.pct_change_5d,
                    "provider": m.provider,
                }
                for m in us_metrics
            ],
            "CN": [
                {
                    "symbol": m.symbol,
                    "close": m.close,
                    "pct_change_1d": m.pct_change_1d,
                    "pct_change_5d": m.pct_change_5d,
                    "provider": m.provider,
                }
                for m in cn_metrics
            ],
        },
        "macro": [
            {
                "series_id": m.series_id,
                "name": m.name,
                "observation_date": m.observation_date.isoformat(),
                "value": m.value,
                "unit": m.unit,
                "source_url": m.source_url,
                "notes": m.notes,
            }
            for m in macro_latest.values()
        ],
        "events": [
            {
                "event_id": e.event_id,
                "title": e.title,
                "summary": e.summary,
                "evidence_level": e.evidence_level.value,
                "is_fact_eligible": allow_as_fact(e),
                "evidence": [ev.model_dump(mode="json") for ev in e.evidence],
                "topics": e.topics,
                "direction": e.direction,
            }
            for e in events
        ],
        "missing_fields": missing,
        "index_note": "指数代码未确认，日报不展示未启用指数。",
    }

    sections: dict[str, Any]
    model_name = None
    if use_llm and settings.llm_configured:
        sections = _llm_sections(verified, settings)
        model_name = settings.llm_model
    else:
        sections = _deterministic_sections(verified)
        if use_llm and not settings.llm_configured:
            missing.append("LLM key missing — used deterministic draft")

    evidence_index: list[Evidence] = []
    for e in events:
        evidence_index.extend(e.evidence)

    report = DailyReport(
        report_id=f"daily-{trade_date.isoformat()}",
        trade_date=trade_date,
        status="draft",
        title=f"indusRadar 日报 {trade_date.isoformat()}",
        summary=sections.get("summary"),
        market_as_of={"US": trade_date.isoformat(), "CN": trade_date.isoformat()},
        sections=sections,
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


def _llm_sections(verified: dict[str, Any], settings: Settings) -> dict[str, Any]:
    prompt_path = REPO_ROOT / "prompts" / "daily_report.md"
    base = prompt_path.read_text(encoding="utf-8") if prompt_path.exists() else ""
    user = (
        f"{base}\n\n## verified_data_json\n{json.dumps(verified, ensure_ascii=False)}\n\n"
        "返回 JSON 对象，字段：summary, core_conclusions, market_data_commentary,"
        "industry_events, watchlist_notes, geo_risk_notes, catalysts_tomorrow,"
        "quality_appendix。数字只能引用 verified_data_json。"
    )
    client = DeepSeekClient(settings)
    result = client.generate_json(system_prompt="你是 indusRadar 中文投研报告编辑。", user_prompt=user)
    return result.parsed


def _deterministic_sections(verified: dict[str, Any]) -> dict[str, Any]:
    us = verified["markets"]["US"]
    cn = verified["markets"]["CN"]
    lines = []
    for m in us[:5]:
        lines.append(f"{m['symbol']} close={m['close']} 1d={m['pct_change_1d']}% ({m['provider']})")
    for m in cn[:5]:
        lines.append(f"{m['symbol']} close={m['close']} 1d={m['pct_change_1d']}% ({m['provider']})")
    ev_lines = [
        f"- [{e['evidence_level']}] {e['title']} ({e['event_id']})"
        for e in verified["events"][:8]
    ]
    return {
        "summary": "确定性草稿：基于已入库行情/宏观/事件，未经 LLM 润色。"
        if verified["events"] or us or cn
        else "暂无可靠公开数据可形成结论。",
        "core_conclusions": "参见下方市场与事件列表；缺数处已列入 missing。",
        "market_data_commentary": "\n".join(lines) or "暂无可靠公开数据",
        "industry_events": "\n".join(ev_lines) or "本期未发现可靠新增事件",
        "watchlist_notes": "一级私营观察池默认 news_only；无可靠公开数据不填订单/稼动率。",
        "geo_risk_notes": "无统一量化模型，不输出伪精确分数。",
        "catalysts_tomorrow": "以已披露日程为准；推测催化需人工确认。",
        "quality_appendix": {
            "missing_fields": verified["missing_fields"],
            "index_note": verified["index_note"],
        },
    }


def _row_to_event(r: EventRow) -> Event:
    evidence = [Evidence.model_validate(e) for e in json.loads(r.evidence_json or "[]")]
    return Event(
        event_id=r.event_id,
        title=r.title,
        summary=r.summary,
        event_date=r.event_date,
        topics=json.loads(r.topics_json or "[]"),
        entities=json.loads(r.entities_json or "[]"),
        direction=r.direction,
        impact_horizon=r.impact_horizon,
        evidence_level=EvidenceLevel(r.evidence_level),
        evidence=evidence,
        open_questions=json.loads(r.open_questions_json or "[]"),
    )
