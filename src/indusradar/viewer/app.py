"""Minimal local viewer — report MD/HTML/PDF download; daily §2 market-core inline."""

from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path

# Prefer editable src layout over any stale installed copy.
_SRC = Path(__file__).resolve().parents[2]  # .../src
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import pandas as pd
import streamlit as st
from sqlalchemy import select

from indusradar import BRAND, __version__
from indusradar.db import models as db_models
from indusradar.db.models import ReportRunRow

_required = ("ReportRunRow",)
_missing = [n for n in _required if not hasattr(db_models, n)]
if _missing:
    raise ImportError(
        f"indusradar.db.models missing {_missing}; loaded from {db_models.__file__}. "
        "Reinstall with: pip install -e '.[dev]' and restart the viewer."
    )
from indusradar.db.session import get_session, init_db
from indusradar.reports.html_export import markdown_to_html_document
from indusradar.reports.pdf import PdfError, ReportArtifacts, discover_reports, ensure_pdf
from indusradar.reports.weekly import week_range
from indusradar.settings import REPO_ROOT, get_settings
from indusradar.viewer.date_markers import inject_daily_report_underlines
from indusradar.viewer.market_core_panel import render_section2_market_core
from indusradar.viewer.report_picker import (
    daily_date_bounds,
    default_daily_date,
    default_weekly_pick_date,
    find_daily,
    index_by_kind,
    resolve_weekly,
    week_friday,
    weekly_date_bounds,
)

st.set_page_config(page_title=BRAND, layout="wide")
st.title(BRAND)
st.caption(f"Local research assistant · v{__version__} · Reports")

settings = get_settings()
init_db(settings)

output_root = REPO_ROOT / "output"
reports = discover_reports(output_root)
daily_map, weekly_map = index_by_kind(reports)

with get_session(settings) as session:
    runs = session.scalars(
        select(ReportRunRow).order_by(ReportRunRow.created_at.desc()).limit(30)
    ).all()
if runs:
    with st.expander("DB report runs", expanded=False):
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "type": r.report_type,
                        "key": r.report_key,
                        "status": r.status,
                        "created": r.created_at.isoformat(),
                        "summary": (r.summary or "")[:120],
                    }
                    for r in runs
                ]
            ),
            width="stretch",
            hide_index=True,
        )

_SECTION2 = re.compile(r"^##\s*2\.\s*市场核心数据.*$", re.M)
_NEXT_SECTION = re.compile(r"^##\s+(?!2\.\s*市场核心数据).+$", re.M)


def _split_daily_around_section2(md_text: str) -> tuple[str, str, str]:
    """Return (before_§2, §2_heading_line, after_§2) for in-report folding."""
    m2 = _SECTION2.search(md_text)
    if not m2:
        return md_text, "", ""
    before = md_text[: m2.start()].rstrip()
    rest = md_text[m2.start() :]
    after_heading = rest.split("\n", 1)
    heading = after_heading[0]
    body_and_rest = after_heading[1] if len(after_heading) > 1 else ""
    m_next = _NEXT_SECTION.search(body_and_rest)
    if m_next:
        after = body_and_rest[m_next.start() :].lstrip()
    else:
        after = ""
    return before, heading, after


def _file_caption(art: ReportArtifacts) -> str:
    available = []
    if art.md:
        available.append("md")
    if art.docx:
        available.append("docx")
    if art.pdf:
        available.append("pdf")
    return f"`{art.stem}` · files: {', '.join(available) or 'none'} · `{art.directory}`"


def _render_report_body(art: ReportArtifacts, runs_list: list) -> str:
    """Render preview; return md_text for downloads."""
    md_text = ""
    if art.md and art.md.exists():
        md_text = art.md.read_text(encoding="utf-8")

    daily_match = re.fullmatch(r"daily-(\d{4}-\d{2}-\d{2})", art.stem)
    if daily_match and md_text:
        trade_date = date.fromisoformat(daily_match.group(1))
        before, _heading, after = _split_daily_around_section2(md_text)

        if before:
            st.markdown(before)
        viz = None
        viz_path = art.directory / f"{art.stem}.market_core.json"
        if viz_path.exists():
            try:
                viz = json.loads(viz_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                viz = None
        with get_session(settings) as session:
            try:
                render_section2_market_core(
                    session, trade_date, settings=settings, viz=None
                )
            except Exception as exc:  # noqa: BLE001
                if viz:
                    st.warning(f"§2 live rebuild failed ({exc}); using sidecar.")
                    render_section2_market_core(
                        session, trade_date, settings=settings, viz=viz
                    )
                else:
                    st.markdown("## 2. 市场核心数据（必填）")
                    st.error(f"市场核心数据不可用: {exc}")
        if after:
            st.markdown(after)
        with st.expander("Raw Markdown source", expanded=False):
            st.code(md_text, language="markdown")
    elif md_text:
        st.markdown(md_text)
        with st.expander("Raw Markdown source", expanded=False):
            st.code(md_text, language="markdown")
    elif runs_list:
        match = next((r for r in runs_list if r.report_key == art.stem), None)
        if match and match.summary:
            st.info(match.summary)
        else:
            st.warning("No Markdown preview available for this report.")
    else:
        st.warning("No Markdown preview available for this report.")
    return md_text


def _render_downloads(art: ReportArtifacts, md_text: str) -> None:
    dl_cols = st.columns(3)
    with dl_cols[0]:
        if art.md and art.md.exists() and md_text:
            st.download_button(
                "Download Markdown",
                data=md_text.encode("utf-8"),
                file_name=art.md.name,
                mime="text/markdown",
                key=f"dl-md-{art.stem}",
            )
        else:
            st.button(
                "Download Markdown",
                disabled=True,
                key=f"dl-md-disabled-{art.stem}",
            )

    with dl_cols[1]:
        if md_text:
            html_doc = markdown_to_html_document(
                md_text, title=art.stem, brand=BRAND
            )
            st.download_button(
                "Download HTML",
                data=html_doc.encode("utf-8"),
                file_name=f"{art.stem}.html",
                mime="text/html",
                key=f"dl-html-{art.stem}",
            )
        else:
            st.button(
                "Download HTML",
                disabled=True,
                key=f"dl-html-disabled-{art.stem}",
            )

    with dl_cols[2]:
        try:
            with st.spinner("Preparing PDF…"):
                pdf_path = ensure_pdf(art)
            st.download_button(
                "Download PDF",
                data=pdf_path.read_bytes(),
                file_name=pdf_path.name,
                mime="application/pdf",
                key=f"dl-pdf-{art.stem}",
            )
        except PdfError as exc:
            st.error(f"PDF unavailable: {exc}")


if not daily_map and not weekly_map:
    st.warning(
        "No reports in output/daily or output/weekly. "
        "Generate with: make daily / make weekly"
    )
else:
    tab_daily, tab_weekly = st.tabs(["日报", "周报"])

    with tab_daily:
        if not daily_map:
            st.info("暂无日报。生成：`make daily`")
        else:
            bounds = daily_date_bounds(daily_map)
            assert bounds is not None
            min_d, max_d = bounds
            default = default_daily_date(daily_map) or max_d
            pick = st.date_input(
                "选择交易日",
                value=default,
                min_value=min_d,
                max_value=max_d,
                key="daily_date_v2",
                help="日历中带红色下划线的日期表示已有日报。",
            )
            # Mark matching days inside the native Streamlit calendar popup.
            inject_daily_report_underlines(set(daily_map))
            day = pick[0] if isinstance(pick, tuple) else pick
            art = find_daily(daily_map, day)
            if art is None:
                st.warning(f"没有 {day.isoformat()} 的日报文件（daily-{day.isoformat()}）。")
            else:
                st.caption(_file_caption(art))
                md_text = _render_report_body(art, runs)
                _render_downloads(art, md_text)

    with tab_weekly:
        if not weekly_map:
            st.info("暂无周报。生成：`make weekly`")
        else:
            today = date.today()
            bounds = weekly_date_bounds(weekly_map, as_of=today)
            default = default_weekly_pick_date(weekly_map, as_of=today)
            if bounds is None or default is None:
                st.info(
                    "已有周报文件，但当周尚未到周五，暂不开放；"
                    "周五后再看本周，或等待更早周次入库。"
                )
            else:
                min_d, max_d = bounds
                st.caption(
                    "周报节点：周一至周五。选中该周任意一天即可；"
                    "若还没到周五，当周不显示（可看之前周报）。"
                )
                pick = st.date_input(
                    "选择周内日期",
                    value=default,
                    min_value=min_d,
                    max_value=max(max_d, today),
                    key="weekly_date",
                )
                day = pick[0] if isinstance(pick, tuple) else pick
                wid, art, note = resolve_weekly(weekly_map, day, as_of=today)
                mon, sun = week_range(wid)
                fri = week_friday(wid)
                st.caption(
                    f"周次 **{wid}** · 周一 {mon.isoformat()} → 周五 {fri.isoformat()}"
                    f"（日历周日 {sun.isoformat()}）"
                )
                if note:
                    st.info(note)
                if art is None:
                    st.warning(f"没有可显示的周报（期望 `weekly-{wid}`）。")
                    have = sorted(weekly_map.keys(), reverse=True)
                    st.caption("磁盘上周报：" + "、".join(have[:12]))
                else:
                    st.caption(_file_caption(art))
                    md_text = _render_report_body(art, runs)
                    _render_downloads(art, md_text)
