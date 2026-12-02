"""Render Daily/Weekly reports to Markdown and DOCX."""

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
        if key == "summary":
            continue
        lines.append(f"## {key}")
        lines.append(_fmt(val))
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
        lines.append("")
    return "\n".join(lines)


def render_weekly_markdown(report: WeeklyReport) -> str:
    lines = [
        f"# {report.title}",
        "",
        f"- 状态: `{report.status}`",
        f"- 周次: {report.week_id}",
        f"- 生成时间: {report.generated_at.isoformat()}",
        "",
        "## 摘要",
        report.summary or "暂无可靠公开数据",
        "",
    ]
    for key, val in report.sections.items():
        if key == "summary":
            continue
        lines.append(f"## {key}")
        lines.append(_fmt(val))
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


def write_docx_from_markdownish(path: Path, title: str, sections: dict[str, Any], footer_lines: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    doc.add_heading(title, level=0)
    for key, val in sections.items():
        doc.add_heading(str(key), level=1)
        text = _fmt(val)
        for para in text.split("\n"):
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
    footer = [f"missing: {', '.join(report.missing_fields) or 'none'}"]
    footer += [
        f"[{e.evidence_id}] {e.level.value} {e.url or ''}" for e in report.evidence_index[:50]
    ]
    docx_path = write_docx_from_markdownish(
        out_dir / f"{report.report_id}.docx",
        report.title,
        {"摘要": report.summary or "", **report.sections},
        footer,
    )
    return md_path, docx_path


def write_weekly_artifacts(report: WeeklyReport, out_dir: Path) -> tuple[Path, Path]:
    md = render_weekly_markdown(report)
    md_path = write_markdown(out_dir / f"{report.report_id}.md", md)
    footer = [f"missing: {', '.join(report.missing_fields) or 'none'}"]
    footer += [
        f"[{e.evidence_id}] {e.level.value} {e.url or ''}" for e in report.evidence_index[:50]
    ]
    docx_path = write_docx_from_markdownish(
        out_dir / f"{report.report_id}.docx",
        report.title,
        {"摘要": report.summary or "", **report.sections},
        footer,
    )
    return md_path, docx_path


def _fmt(val: Any) -> str:
    if val is None:
        return "暂无可靠公开数据"
    if isinstance(val, str):
        return val
    return json.dumps(val, ensure_ascii=False, indent=2)
