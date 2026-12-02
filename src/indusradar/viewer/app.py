"""Minimal local viewer — status, market, news, events, reports."""

from __future__ import annotations

import sys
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
from indusradar.db.models import (
    DailyMetricRow,
    EventRow,
    MacroObservationRow,
    MarketObservationRow,
    RawDocumentRow,
    ReportRunRow,
)

# Fail fast with a clear message if an old package shadow is loaded.
_required = ("DailyMetricRow", "MacroObservationRow", "EventRow", "ReportRunRow")
_missing = [n for n in _required if not hasattr(db_models, n)]
if _missing:
    raise ImportError(
        f"indusradar.db.models missing {_missing}; loaded from {db_models.__file__}. "
        "Reinstall with: pip install -e '.[dev]' and restart the viewer."
    )
from indusradar.db.session import get_session, init_db
from indusradar.doctor import run_doctor
from indusradar.reports.pdf import PdfError, discover_reports, ensure_pdf
from indusradar.settings import REPO_ROOT, get_settings

st.set_page_config(page_title=BRAND, layout="wide")
st.title(BRAND)
st.caption(f"Local research assistant · v{__version__}")

settings = get_settings()
init_db(settings)

tabs = st.tabs(["Status", "Market", "Macro", "News", "Events", "Reports"])

with tabs[0]:
    report = run_doctor(settings)
    st.write("Overall:", "OK" if report.ok else "Issues")
    st.dataframe(
        [{"check": c.name, "ok": c.ok, "detail": c.detail} for c in report.checks],
        width="stretch",
        hide_index=True,
    )

with tabs[1]:
    with get_session(settings) as session:
        rows = session.scalars(
            select(MarketObservationRow)
            .order_by(MarketObservationRow.trade_date.desc(), MarketObservationRow.symbol)
            .limit(300)
        ).all()
        metrics = session.scalars(
            select(DailyMetricRow).order_by(DailyMetricRow.trade_date.desc()).limit(200)
        ).all()
    if not rows:
        st.warning("No market rows. Run: indusradar collect")
    else:
        st.subheader("Observations")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "date": r.trade_date.isoformat(),
                        "symbol": r.symbol,
                        "mkt": r.market,
                        "close": r.close,
                        "pct": r.pct_change,
                        "provider": r.provider,
                        "mock": r.is_mock,
                    }
                    for r in rows
                ]
            ),
            width="stretch",
            hide_index=True,
        )
    if metrics:
        st.subheader("Daily metrics")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "date": m.trade_date.isoformat(),
                        "symbol": m.symbol,
                        "mkt": m.market,
                        "close": m.close,
                        "1d%": m.pct_change_1d,
                        "5d%": m.pct_change_5d,
                        "provider": m.provider,
                    }
                    for m in metrics
                ]
            ),
            width="stretch",
            hide_index=True,
        )

with tabs[2]:
    with get_session(settings) as session:
        macros = session.scalars(
            select(MacroObservationRow)
            .order_by(MacroObservationRow.observation_date.desc())
            .limit(100)
        ).all()
    if not macros:
        st.warning("No macro rows yet.")
    else:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "date": m.observation_date.isoformat(),
                        "series": m.series_id,
                        "name": m.name,
                        "value": m.value,
                        "unit": m.unit,
                        "notes": m.notes,
                    }
                    for m in macros
                ]
            ),
            width="stretch",
            hide_index=True,
        )

with tabs[3]:
    with get_session(settings) as session:
        docs = session.scalars(
            select(RawDocumentRow).order_by(RawDocumentRow.fetched_at.desc()).limit(100)
        ).all()
    if not docs:
        st.warning("No news rows.")
    else:
        for d in docs:
            st.markdown(f"**{d.title}**" + (" · mock" if d.is_mock else ""))
            st.caption(f"{d.publisher} · {d.source_id} · tier {d.source_tier}")
            if d.summary:
                st.write(d.summary[:500])
            st.write(d.url)
            st.divider()

with tabs[4]:
    with get_session(settings) as session:
        events = session.scalars(select(EventRow).order_by(EventRow.created_at.desc()).limit(50)).all()
    if not events:
        st.warning("No events. Run: indusradar extract-events")
    else:
        for e in events:
            st.markdown(f"**[{e.evidence_level}] {e.title}** (`{e.event_id}`)")
            st.write(e.summary)
            st.caption(f"flags={e.quality_flags_json} model={e.model_name}")
            st.divider()

with tabs[5]:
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

        md_text = ""
        if art.md and art.md.exists():
            md_text = art.md.read_text(encoding="utf-8")
            st.markdown(md_text)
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
