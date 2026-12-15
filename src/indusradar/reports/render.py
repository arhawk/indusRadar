"""Render Daily/Weekly reports to Markdown and DOCX (daily follows Word outline order)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from docx import Document

from indusradar.schemas import DailyReport, WeeklyReport


def render_daily_markdown(report: DailyReport) -> str:
    lines = [
        f"# {report.title}",
        "",
        "算力/半导体/光模块【每日投研日报｜数据槽位版】",
        "",
        f"- 状态: `{report.status}`",
        f"- 交易日: {report.trade_date.isoformat()}",
        f"- 生成时间: {report.generated_at.isoformat()}",
        f"- 模型: {report.model_name or 'deterministic'}",
        "",
        "## 摘要",
        report.summary or "暂无可靠公开数据",
        "",
    ]
    for key, val in report.sections.items():
        title = _daily_heading(key)
        lines.append(f"## {title}")
        lines.extend(_fmt_lines(val))
        lines.append("")
    if report.missing_fields:
        lines.append("## 缺失项清单")
        for m in report.missing_fields:
            lines.append(f"- {m}")
        lines.append("")
    if report.evidence_index:
        lines.append("## 来源索引")
        for e in report.evidence_index:
            lines.append(
                f"- [{e.evidence_id}] level={e.level.value} source={e.source_id} {e.url or ''}"
            )
        lines.append("")
    return "\n".join(lines)


def render_weekly_markdown(report: WeeklyReport) -> str:
    lines = [
        f"# {report.title}",
        "",
        "算力/半导体/光模块【周度投研周报｜数据槽位版】",
        "",
        f"- 状态: `{report.status}`",
        f"- 周次: {report.week_id}",
        f"- 生成时间: {report.generated_at.isoformat()}",
        f"- 模型: {report.model_name or 'deterministic'}",
        "",
        "## 摘要",
        report.summary or "暂无可靠公开数据",
        "",
    ]
    for key, val in report.sections.items():
        if key == "summary":
            continue
        lines.append(f"## {_weekly_heading(key)}")
        lines.extend(_fmt_lines(val))
        lines.append("")
    if report.missing_fields:
        lines.append("## 缺失项")
        for m in report.missing_fields:
            lines.append(f"- {m}")
        lines.append("")
    if report.evidence_index:
        lines.append("## 来源索引")
        for e in report.evidence_index:
            lines.append(
                f"- [{e.evidence_id}] level={e.level.value} source={e.source_id} {e.url or ''}"
            )
    return "\n".join(lines)


def write_markdown(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def write_daily_docx(report: DailyReport, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_heading(report.title, level=0)
    doc.add_paragraph("算力/半导体/光模块【每日投研日报｜数据槽位版】")
    doc.add_paragraph(
        f"状态={report.status} | 交易日={report.trade_date.isoformat()} | "
        f"生成={report.generated_at.isoformat()}"
    )
    doc.add_heading("摘要", level=1)
    doc.add_paragraph(report.summary or "暂无可靠公开数据")

    for key, val in report.sections.items():
        doc.add_heading(_daily_heading(key), level=1)
        _add_structured(doc, val, level=2)

    doc.add_heading("缺失项清单", level=1)
    if report.missing_fields:
        for m in report.missing_fields:
            doc.add_paragraph(m, style="List Bullet")
    else:
        doc.add_paragraph("无")

    doc.add_heading("来源索引", level=1)
    for e in report.evidence_index[:80]:
        doc.add_paragraph(
            f"[{e.evidence_id}] level={e.level.value} source={e.source_id} {e.url or ''}",
            style="List Bullet",
        )
    doc.save(path)
    return path


def write_docx_from_markdownish(
    path: Path, title: str, sections: dict[str, Any], footer_lines: list[str]
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_heading(title, level=0)
    for key, val in sections.items():
        doc.add_heading(str(key), level=1)
        for para in _fmt(val).split("\n"):
            doc.add_paragraph(para)
    if footer_lines:
        doc.add_heading("附录", level=1)
        for line in footer_lines:
            doc.add_paragraph(line)
    doc.save(path)
    return path


def write_daily_artifacts(report: DailyReport, out_dir: Path) -> tuple[Path, Path]:
    md = render_daily_markdown(report)
    md_path = write_markdown(out_dir / f"{report.report_id}.md", md)
    docx_path = write_daily_docx(report, out_dir / f"{report.report_id}.docx")
    if report.market_core_viz:
        viz_path = out_dir / f"{report.report_id}.market_core.json"
        viz_path.write_text(
            json.dumps(report.market_core_viz, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    return md_path, docx_path


def write_weekly_docx(report: WeeklyReport, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_heading(report.title, level=0)
    doc.add_paragraph("算力/半导体/光模块【周度投研周报｜数据槽位版】")
    doc.add_paragraph(
        f"状态={report.status} | 周次={report.week_id} | 生成={report.generated_at.isoformat()}"
    )
    doc.add_heading("摘要", level=1)
    doc.add_paragraph(report.summary or "暂无可靠公开数据")
    for key, val in report.sections.items():
        if key == "summary":
            continue
        doc.add_heading(_weekly_heading(key), level=1)
        _add_structured(doc, val, level=2)
    doc.add_heading("缺失项", level=1)
    if report.missing_fields:
        for m in report.missing_fields:
            doc.add_paragraph(m, style="List Bullet")
    else:
        doc.add_paragraph("无")
    doc.add_heading("来源索引", level=1)
    for e in report.evidence_index[:80]:
        doc.add_paragraph(
            f"[{e.evidence_id}] level={e.level.value} source={e.source_id} {e.url or ''}",
            style="List Bullet",
        )
    doc.save(path)
    return path


def write_weekly_artifacts(report: WeeklyReport, out_dir: Path) -> tuple[Path, Path]:
    md = render_weekly_markdown(report)
    md_path = write_markdown(out_dir / f"{report.report_id}.md", md)
    docx_path = write_weekly_docx(report, out_dir / f"{report.report_id}.docx")
    return md_path, docx_path


def _daily_heading(key: str) -> str:
    mapping = {
        "1_当日核心结论": "1. 当日核心结论（1句话量化）",
        "2_市场核心数据": "2. 市场核心数据（必填）",
        "3_产业当日真实数据": "3. 产业当日真实数据（硬核落地）",
        "4_一级组合标的投资跟踪": "4. 一级组合标的投资跟踪与研究判断",
        "4_一级组合标的当日跟踪": "4. 一级组合标的投资跟踪与研究判断",
        "5_宏观环境地缘风险与组合影响": "5. 宏观环境、地缘风险与组合影响",
        "5_地缘风险当日观察": "5. 宏观环境、地缘风险与组合影响",
        "6_未来催化事件与关键观察": "6. 未来催化事件与关键观察指标",
        "6_明日重点催化与观察清单": "6. 未来催化事件与关键观察指标",
        "7_研究数据质量与证据完整性": "7. 研究数据质量、证据完整性与结论限制",
        "7_数据质量与来源": "7. 研究数据质量、证据完整性与结论限制",
        "固定备注池": "固定备注池（用户提供，未独立验证）",
    }
    return mapping.get(key, key)


def _weekly_heading(key: str) -> str:
    mapping = {
        "1_本周一句话定量总结": "1. 本周一句话定量总结",
        "2_全局宏观数据": "2. 全局宏观数据（周度定调）",
        "3_细分赛道周度量化数据": "3. 细分赛道周度量化数据",
        "4_二级标的周度跟踪": "4. 二级标的周度跟踪",
        "5_一级组合周度优先级": "5. 一级组合【周度优先级重排】",
        "6_三大情景压力测试": "6. 三大情景压力测试（假设推演）",
        "7_本周风险量化汇总": "7. 本周风险量化汇总",
        "8_下周实操动作": "8. 下周实操动作",
        "9_周度产业认知迭代": "9. 周度产业认知迭代",
        "研究假设复核": "研究假设复核（Thesis Registry）",
        "本周重要事件历史": "本周重要事件历史",
        "固定备注池": "固定备注池（研究假设，未独立验证）",
    }
    return mapping.get(key, key)


def _add_structured(doc: Document, val: Any, level: int = 2) -> None:
    if isinstance(val, dict):
        for k, v in val.items():
            if str(k).startswith("_"):
                continue
            if isinstance(v, (dict, list)):
                doc.add_heading(str(k), level=min(level, 3))
                _add_structured(doc, v, level=min(level + 1, 3))
            else:
                doc.add_paragraph(f"{k}：{_fmt(v)}")
    elif isinstance(val, list):
        for item in val:
            if isinstance(item, (dict, list)):
                _add_structured(doc, item, level=level)
            else:
                doc.add_paragraph(str(item), style="List Number")
    else:
        doc.add_paragraph(_fmt(val))


def _fmt_lines(val: Any, indent: int = 0) -> list[str]:
    pad = "  " * indent
    if val is None:
        return [f"{pad}暂无可靠公开数据"]
    if isinstance(val, str):
        return [f"{pad}{val}"]
    if isinstance(val, list):
        lines: list[str] = []
        for i, item in enumerate(val, 1):
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}{i}.")
                lines.extend(_fmt_lines(item, indent + 1))
            else:
                lines.append(f"{pad}{i}. {item}")
        return lines
    if isinstance(val, dict):
        lines = []
        for k, v in val.items():
            if str(k).startswith("_"):
                continue
            if isinstance(v, dict) and "display" in v and "status" in v:
                lines.append(f"{pad}- **{k}**：{_fmt(v)}")
            elif isinstance(v, (dict, list)):
                lines.append(f"{pad}- **{k}**")
                lines.extend(_fmt_lines(v, indent + 1))
            else:
                lines.append(f"{pad}- **{k}**：{_fmt(v)}")
        return lines
    return [f"{pad}{json.dumps(val, ensure_ascii=False)}"]


def _fmt_research_zones(val: dict[str, Any]) -> str:
    """Round-6: render 正式 / 待核验 / 异常 as independent blocks (not display-only)."""
    lines: list[str] = []
    coll = val.get("collection_status")
    evid = val.get("evidence_status")
    data = val.get("data_status") or val.get("status")
    if coll or evid or data:
        lines.append(
            f"状态：collection={coll or '—'} · evidence={evid or '—'} · data={data or '—'}"
        )

    formal = val.get("items") if isinstance(val.get("items"), list) else None
    pending = val.get("pending_verification") if isinstance(val.get("pending_verification"), list) else None
    anomaly = val.get("anomaly_review") if isinstance(val.get("anomaly_review"), list) else None
    # Also accept explicit zone blobs.
    zones = val.get("zones") if isinstance(val.get("zones"), dict) else None
    if zones:
        formal = zones.get("formal", formal)
        pending = zones.get("pending", pending)
        anomaly = zones.get("anomaly", anomaly)

    def _line_item(it: dict[str, Any]) -> str:
        bits = [
            str(it.get("ticker") or ""),
            str(it.get("fiscal_period") or it.get("period") or ""),
            str(it.get("account_type") or it.get("kind") or ""),
            f"{it.get('value_usd_bn')}bn" if it.get("value_usd_bn") is not None else "",
            f"verify={it.get('verification_status')}" if it.get("verification_status") else "",
        ]
        if it.get("change_status") and it.get("change_status") not in {
            "UNDETERMINED",
            "INVALID_COMPARISON",
        }:
            bits.append(f"change={it.get('change_status')}")
            if it.get("yoy_pct") is not None:
                bits.append(f"YoY {it['yoy_pct']:+.1f}%")
        if it.get("url"):
            bits.append(f"url={it.get('url')}")
        if it.get("source_excerpt"):
            bits.append(f"excerpt={(it.get('source_excerpt') or '')[:120]}")
        return " · ".join(b for b in bits if b)

    lines.append("【正式数据区】")
    if formal:
        lines.extend(f"  - {_line_item(it)}" for it in formal[:12] if isinstance(it, dict))
    else:
        lines.append("  - （空）仅 VERIFIED 且口径一致的数据可进入本区")

    lines.append("【待核验区】")
    if pending:
        lines.extend(f"  - {_line_item(it)}" for it in pending[:12] if isinstance(it, dict))
    else:
        lines.append("  - （空）")

    lines.append("【异常核验区】")
    if anomaly:
        lines.extend(f"  - {_line_item(it)}" for it in anomaly[:12] if isinstance(it, dict))
    else:
        lines.append("  - （空）")

    # Fallback one-liner for slots without zone payloads (quote/orders/cut).
    if formal is None and pending is None and anomaly is None:
        return str(val.get("display") or val.get("status") or "")
    note = val.get("note") or val.get("missing_reason")
    if note:
        lines.append(f"说明：{note}")
    return "\n".join(lines)


def _fmt(val: Any) -> str:
    if val is None:
        return "暂无可靠公开数据"
    if isinstance(val, str):
        return val
    # Compact NOT_AVAILABLE / evidence-slot dicts in markdown/docx
    if isinstance(val, dict) and "display" in val and "status" in val:
        # CapEx (and any slot exposing zone lists) → independent three-zone render.
        if (
            isinstance(val.get("items"), list)
            or isinstance(val.get("pending_verification"), list)
            or isinstance(val.get("anomaly_review"), list)
            or isinstance(val.get("zones"), dict)
        ):
            return _fmt_research_zones(val)
        return str(val.get("display") or val.get("status"))
    return json.dumps(val, ensure_ascii=False, indent=2)
