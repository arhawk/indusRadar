"""Minimal local viewer — report MD/PDF download + daily market-core viz."""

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
from indusradar.reports.pdf import PdfError, discover_reports, ensure_pdf
from indusradar.settings import REPO_ROOT, get_settings
from indusradar.viewer.market_core_panel import render_market_core_panel

st.set_page_config(page_title=BRAND, layout="wide")
st.title(BRAND)
st.caption(f"Local research assistant · v{__version__} · Reports")

settings = get_settings()
init_db(settings)

output_root = REPO_ROOT / "output"
reports = discover_reports(output_root)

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

if not reports:
    st.warning(
        "No reports in output/daily or output/weekly. "
        "Generate with: indusradar generate-daily / generate-weekly"
    )
else:
    labels = [r.label for r in reports]
    chosen = st.selectbox("Report", labels, index=0)
    art = next(r for r in reports if r.label == chosen)

    available = []
    if art.md:
        available.append("md")
    if art.docx:
        available.append("docx")
    if art.pdf:
        available.append("pdf")
    st.caption(
        f"`{art.stem}` · files: {', '.join(available) or 'none'} · `{art.directory}`"
    )

    # Daily-only market-core visualization (weekly unchanged).
    daily_match = re.fullmatch(r"daily-(\d{4}-\d{2}-\d{2})", art.stem)
    if daily_match:
        trade_date = date.fromisoformat(daily_match.group(1))
        viz = None
        viz_path = art.directory / f"{art.stem}.market_core.json"
        if viz_path.exists():
            try:
                viz = json.loads(viz_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                viz = None
        with get_session(settings) as session:
            # Prefer live DB rebuild so yield history charts stay complete;
            # fall back to sidecar regions-only payload if DB empty.
            try:
                render_market_core_panel(
                    session, trade_date, settings=settings, viz=None
                )
            except Exception as exc:  # noqa: BLE001
                if viz:
                    st.warning(f"Live viz rebuild failed ({exc}); using sidecar.")
                    render_market_core_panel(
                        session, trade_date, settings=settings, viz=viz
                    )
                else:
                    st.error(f"Market-core viz unavailable: {exc}")
        st.divider()

    md_text = ""
    if art.md and art.md.exists():
        md_text = art.md.read_text(encoding="utf-8")
        with st.expander("完整日报 Markdown", expanded=True):
            st.markdown(md_text)
        with st.expander("Raw Markdown source", expanded=False):
            st.code(md_text, language="markdown")
    elif runs:
        match = next((r for r in runs if r.report_key == art.stem), None)
        if match and match.summary:
            st.info(match.summary)
        else:
            st.warning("No Markdown preview available for this report.")
    else:
        st.warning("No Markdown preview available for this report.")

    dl_cols = st.columns(2)
    with dl_cols[0]:
        if art.md and art.md.exists():
            st.download_button(
                "Download Markdown",
                data=md_text.encode("utf-8"),
                file_name=art.md.name,
                mime="text/markdown",
                key=f"dl-md-{art.stem}",
            )
        else:
            st.button("Download Markdown", disabled=True, key=f"dl-md-disabled-{art.stem}")

    with dl_cols[1]:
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
