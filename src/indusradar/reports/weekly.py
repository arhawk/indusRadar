"""Weekly report from daily metrics/events — change-focused, no invented returns."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import DailyMetricRow, EventRow, ReportRunRow
from indusradar.llm.deepseek import DeepSeekClient
from indusradar.reports.daily import _row_to_event
from indusradar.schemas import Evidence, WeeklyReport
from indusradar.settings import REPO_ROOT, Settings, get_settings

PROMPT_VERSION = "weekly_report_v1"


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
    metrics = session.scalars(
        select(DailyMetricRow).where(
            DailyMetricRow.trade_date >= start,
            DailyMetricRow.trade_date <= end,
        )
    ).all()
    events = [_row_to_event(r) for r in session.scalars(select(EventRow).limit(50)).all()]

    # symbol week change from first->last close in week
    by_sym: dict[tuple[str, str], list[DailyMetricRow]] = {}
    for m in metrics:
        by_sym.setdefault((m.symbol, m.market), []).append(m)
    week_moves = []
    for (symbol, market), rows in sorted(by_sym.items()):
        rows = sorted(rows, key=lambda r: r.trade_date)
        if not rows or rows[0].close is None or rows[-1].close is None or not rows[0].close:
            continue
        pct = round((rows[-1].close - rows[0].close) / rows[0].close * 100, 4)
        week_moves.append(
            {
                "symbol": symbol,
                "market": market,
                "from": rows[0].trade_date.isoformat(),
                "to": rows[-1].trade_date.isoformat(),
                "pct_week": pct,
                "provider": rows[-1].provider,
            }
        )

    missing = []
    if not week_moves:
        missing.append("weekly market moves")
    if not events:
        missing.append("events")

    verified = {
        "week_id": week_id,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "week_moves": week_moves,
        "events": [
            {
                "event_id": e.event_id,
                "title": e.title,
                "evidence_level": e.evidence_level.value,
                "direction": e.direction,
                "topics": e.topics,
            }
            for e in events
        ],
        "missing_fields": missing,
        "scenario_note": "缺少组合权重时只做定性情景，不计算组合收益率。",
    }

    if use_llm and settings.llm_configured:
        sections = _llm_sections(verified, settings)
        model_name = settings.llm_model
    else:
        sections = {
            "summary": f"周报草稿 {week_id}：{len(week_moves)} 个标的周变化，{len(events)} 条事件。",
            "market_week": week_moves,
            "event_changes": "新增/持续/反转需人工对照上周；本版列出本期事件清单。",
            "cognition_iteration": "待人工审核。",
            "priority_suggestions": "仅待审核观察，不自动改权重。",
            "scenarios": verified["scenario_note"],
            "quality_appendix": {"missing_fields": missing},
        }
        model_name = None
        if use_llm and not settings.llm_configured:
            missing.append("LLM key missing — deterministic weekly draft")

    evidence_index: list[Evidence] = []
    for e in events:
        evidence_index.extend(e.evidence)

    report = WeeklyReport(
        report_id=f"weekly-{week_id}",
        week_id=week_id,
        status="draft",
        title=f"indusRadar 周报 {week_id}",
        summary=sections.get("summary") if isinstance(sections.get("summary"), str) else None,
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


def _llm_sections(verified: dict[str, Any], settings: Settings) -> dict[str, Any]:
    prompt_path = REPO_ROOT / "prompts" / "weekly_report.md"
    base = prompt_path.read_text(encoding="utf-8") if prompt_path.exists() else ""
    user = (
        f"{base}\n\n## verified_data_json\n{json.dumps(verified, ensure_ascii=False)}\n\n"
        "返回 JSON：summary, market_week, event_changes, cognition_iteration,"
        "priority_suggestions, scenarios, quality_appendix。"
        "禁止编造收益率或仓位。"
    )
    client = DeepSeekClient(settings)
    return client.generate_json(
        system_prompt="你是 indusRadar 中文周报编辑。",
        user_prompt=user,
    ).parsed
