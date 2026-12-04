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
        "4_一级组合标的当日跟踪": "4. 一级组合标的【当日跟踪】",
        "5_地缘风险当日观察": "5. 地缘风险当日观察",
        "6_明日重点催化与观察清单": "6. 明日重点催化 & 观察清单",
        "7_数据质量与来源": "7. 数据质量与来源",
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


def _fmt(val: Any) -> str:
    if val is None:
        return "暂无可靠公开数据"
    if isinstance(val, str):
        return val
    # Compact NOT_AVAILABLE / evidence-slot dicts in markdown/docx
    if isinstance(val, dict) and "display" in val and "status" in val:
        return str(val.get("display") or val.get("status"))
    return json.dumps(val, ensure_ascii=False, indent=2)
