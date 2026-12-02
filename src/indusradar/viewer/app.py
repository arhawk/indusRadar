"""Minimal local viewer — human-readable tables; report MD/PDF download."""

from __future__ import annotations

import json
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

# Index / focus symbols for compact charts (order = display priority).
_CHART_FOCUS = (
    "nasdaq_composite",
    "sox",
    "us_semi_etf_smh",
    "NVDA",
    "cn_semiconductor",
    "cn_chip_etf",
    "cn_optical_module",
)

st.set_page_config(page_title=BRAND, layout="wide")
st.title(BRAND)
st.caption(f"Local research assistant · v{__version__}")

settings = get_settings()
init_db(settings)

# Market first so charts are visible on load (Status was hiding them).
tabs = st.tabs(["Market", "Macro", "Status", "News", "Events", "Reports"])

with tabs[0]:
    with get_session(settings) as session:
        rows = session.scalars(
            select(MarketObservationRow)
            .where(MarketObservationRow.is_mock.is_(False))
            .order_by(MarketObservationRow.trade_date.desc(), MarketObservationRow.symbol)
            .limit(400)
        ).all()
        metrics = session.scalars(
            select(DailyMetricRow).order_by(DailyMetricRow.trade_date.desc()).limit(300)
        ).all()
    if not rows and not metrics:
        st.warning("No market rows. Run: indusradar collect")
    else:
        # Prefer daily metrics; fall back to observation pct_change for bars.
        metrics_df = pd.DataFrame(
            [
                {
                    "date": m.trade_date,
                    "symbol": m.symbol,
                    "mkt": m.market,
                    "close": m.close,
                    "1d%": m.pct_change_1d,
                    "5d%": m.pct_change_5d,
                    "provider": m.provider,
                }
                for m in metrics
            ]
        ) if metrics else pd.DataFrame()
        if metrics_df.empty and rows:
            metrics_df = pd.DataFrame(
                [
                    {
                        "date": r.trade_date,
                        "symbol": r.symbol,
                        "mkt": r.market,
                        "close": r.close,
                        "1d%": r.pct_change,
                        "5d%": None,
                        "provider": r.provider,
                    }
                    for r in rows
                    if r.pct_change is not None or r.close is not None
                ]
            )

        charted = False
        if not metrics_df.empty and metrics_df["1d%"].notna().any():
            latest_day = metrics_df["date"].max()
            day = metrics_df[metrics_df["date"] == latest_day].copy()
            focus = day[day["symbol"].isin(_CHART_FOCUS)].set_index("symbol")
            ordered = [s for s in _CHART_FOCUS if s in focus.index]
            others = (
                day[~day["symbol"].isin(_CHART_FOCUS)]
                .dropna(subset=["1d%"])
                .sort_values("1d%", key=lambda s: s.abs(), ascending=False)
                .head(8)["symbol"]
                .tolist()
            )
            bar = day.set_index("symbol").reindex(ordered + others).dropna(subset=["1d%"])
            if not bar.empty:
                st.subheader(f"1d% · {latest_day.isoformat() if hasattr(latest_day, 'isoformat') else latest_day}")
                st.caption("Indices / NVDA / top movers — scroll if needed")
                st.bar_chart(bar[["1d%"]], height=260)
                charted = True

            focus_hist = metrics_df[metrics_df["symbol"].isin(_CHART_FOCUS)].dropna(subset=["close"])
            if not focus_hist.empty:
                pivot = (
                    focus_hist.pivot_table(index="date", columns="symbol", values="close", aggfunc="last")
                    .sort_index()
                    .tail(12)
                )
                pivot = pivot[[c for c in _CHART_FOCUS if c in pivot.columns and pivot[c].notna().sum() >= 2]]
                if not pivot.empty:
                    st.subheader("Close · recent sessions (focus)")
                    st.line_chart(pivot, height=260)
                    charted = True
        if not charted:
            st.info("No chartable 1d%/close series yet. Run: indusradar metrics --date YYYY-MM-DD")

        if rows:
            st.subheader("Latest observations (non-mock)")
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "date": r.trade_date.isoformat(),
                            "name": r.display_name or r.symbol,
                            "symbol": r.symbol,
                            "mkt": r.market,
                            "close": r.close,
                            "1d%": r.pct_change,
                            "provider": r.provider,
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

with tabs[1]:
    with get_session(settings) as session:
        macros = session.scalars(
            select(MacroObservationRow)
            .order_by(MacroObservationRow.observation_date.desc())
            .limit(200)
        ).all()
    if not macros:
        st.warning("No macro rows yet. Run: indusradar collect (FRED / Yahoo proxy)")
    else:
        macro_df = pd.DataFrame(
            [
                {
                    "date": m.observation_date,
                    "series": m.series_id,
                    "value": m.value,
                    "provider": m.provider,
                }
                for m in macros
            ]
        )
        pref = {"fred_csv": 0, "yfinance_proxy": 1}
        macro_df["_rank"] = macro_df["provider"].map(lambda p: pref.get(p, 9))
        macro_df = (
            macro_df.sort_values(["series", "date", "_rank"])
            .drop_duplicates(subset=["series", "date"], keep="first")
            .drop(columns=["_rank"])
        )
        st.subheader("Macro lines (DGS2 / DGS10 / USD proxy)")
        series_order = ["DGS2", "DGS10", "DTWEXBGS"]
        chart_cols = st.columns(len(series_order))
        for col, sid in zip(chart_cols, series_order):
            sub = (
                macro_df[macro_df["series"] == sid]
                .sort_values("date")
                .tail(30)
                .set_index("date")[["value"]]
                .rename(columns={"value": sid})
            )
            with col:
                if len(sub) >= 2:
                    st.caption(sid)
                    st.line_chart(sub, height=200)
                else:
                    st.caption(f"{sid}: not enough points")

        latest: dict[tuple[str, str], MacroObservationRow] = {}
        for m in macros:
            latest.setdefault((m.series_id, m.provider), m)
        st.subheader("Latest by series")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "series": m.series_id,
                        "name": m.name,
                        "date": m.observation_date.isoformat(),
                        "value": m.value,
                        "unit": m.unit,
                        "provider": m.provider,
                        "note": (m.notes or "")[:80],
                    }
                    for m in sorted(latest.values(), key=lambda x: x.series_id)
                ]
            ),
            width="stretch",
            hide_index=True,
        )
        with st.expander("Full macro history (recent)", expanded=False):
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "date": m.observation_date.isoformat(),
                            "series": m.series_id,
                            "value": m.value,
                            "provider": m.provider,
                        }
                        for m in macros
                    ]
                ),
                width="stretch",
                hide_index=True,
            )

with tabs[2]:
    report = run_doctor(settings)
    st.write("Overall:", "OK" if report.ok else "Issues")
    st.caption("Charts live under Market (1d%/close) and Macro (yields/USD).")
    st.dataframe(
        [{"check": c.name, "ok": c.ok, "detail": c.detail} for c in report.checks],
        width="stretch",
        hide_index=True,
    )

with tabs[3]:
    with get_session(settings) as session:
        docs = session.scalars(
            select(RawDocumentRow)
            .where(RawDocumentRow.is_mock.is_(False))
            .order_by(RawDocumentRow.fetched_at.desc())
            .limit(80)
        ).all()
    if not docs:
        st.warning("No news rows.")
    else:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "title": d.title[:120],
                        "publisher": d.publisher,
                        "source": d.source_id,
                        "tier": d.source_tier,
                        "url": d.url,
                    }
                    for d in docs
                ]
            ),
            width="stretch",
            hide_index=True,
        )
        with st.expander("News summaries", expanded=False):
            for d in docs[:20]:
                st.markdown(f"**{d.title}**")
                st.caption(f"{d.publisher} · {d.source_id}")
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
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "level": e.evidence_level,
                        "title": e.title[:100],
                        "direction": e.direction,
                        "model": e.model_name,
                        "id": e.event_id,
                    }
                    for e in events
                ]
            ),
            width="stretch",
            hide_index=True,
        )
        for e in events:
            st.markdown(f"**[{e.evidence_level}] {e.title}**")
            st.write(e.summary)
            with st.expander(f"Evidence / flags · {e.event_id}", expanded=False):
                st.caption(f"model={e.model_name}")
                try:
                    flags = json.loads(e.quality_flags_json or "[]")
                except json.JSONDecodeError:
                    flags = e.quality_flags_json
                st.write("quality_flags:", flags)
                try:
                    evidence = json.loads(e.evidence_json or "[]")
                except json.JSONDecodeError:
                    evidence = e.evidence_json
                st.json(evidence)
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
