"""HTML export from report Markdown."""

from __future__ import annotations

from indusradar.reports.html_export import markdown_to_html_document


def test_markdown_to_html_document_basic():
    md = """# indusRadar 日报 2026-12-14

## 4. 一级组合标的【当日跟踪】

- **观察池**：新凯来、寅谱
- **今日新增正面信号**
  1. 暂无可靠证据判断
- **当日配置判断**
  1. 暂缓判断：新凯来、寅谱

## 5. 地缘风险当日打分（0–10分）

- **海外切割风险**：暂无可靠评分 — 说明
"""
    html_doc = markdown_to_html_document(md, title="daily-2026-12-14", brand="indusRadar")
    assert html_doc.startswith("<!DOCTYPE html>")
    assert 'lang="zh-CN"' in html_doc
    assert "<h1>" in html_doc
    assert "一级组合标的" in html_doc
    assert "<ul>" in html_doc
    assert "<ol>" in html_doc
    assert "portfolio_status" not in html_doc
    assert "charset=\"utf-8\"" in html_doc
