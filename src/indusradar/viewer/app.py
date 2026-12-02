"""Minimal local viewer — status, mock market, mock news. No auth."""

from __future__ import annotations

import sys
from pathlib import Path

# Allow `streamlit run path/to/app.py` without install quirks on editable src layout.
_SRC = Path(__file__).resolve().parents[2]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import pandas as pd
import streamlit as st
from sqlalchemy import select

from indusradar import BRAND, __version__
from indusradar.db.models import MarketObservationRow, RawDocumentRow
from indusradar.db.session import get_session, init_db
from indusradar.doctor import run_doctor
from indusradar.settings import get_settings

st.set_page_config(page_title=BRAND, layout="wide")

st.title(BRAND)
st.caption(f"Local research assistant · v{__version__} · Phase 0 (mock data OK)")

settings = get_settings()
init_db(settings)

tab_status, tab_market, tab_news = st.tabs(["Status", "Market (mock)", "News (mock)"])

with tab_status:
    report = run_doctor(settings)
    st.subheader("Doctor")
    st.write("Overall:", "✅ OK" if report.ok else "❌ Issues")
    st.dataframe(
        [
            {"check": c.name, "ok": c.ok, "detail": c.detail}
            for c in report.checks
        ],
        width="stretch",
        hide_index=True,
    )
    st.info(
        "LLM key is never shown. Empty DeepSeek key is fine for Phase 0 mock collect."
    )

with tab_market:
    with get_session(settings) as session:
        rows = session.scalars(
            select(MarketObservationRow).order_by(
                MarketObservationRow.trade_date.desc(),
                MarketObservationRow.symbol,
            ).limit(200)
        ).all()
    if not rows:
        st.warning("No market rows yet. Run: `indusradar collect-mock`")
    else:
        df = pd.DataFrame(
            [
                {
                    "trade_date": r.trade_date.isoformat(),
                    "symbol": r.symbol,
                    "name": r.display_name,
                    "close": r.close,
                    "pct_change": r.pct_change,
                    "provider": r.provider,
                    "mock": r.is_mock,
                }
                for r in rows
            ]
        )
        st.dataframe(df, width="stretch", hide_index=True)
        if df["mock"].any():
            st.caption("Rows marked mock are synthetic — not live prices.")

with tab_news:
    with get_session(settings) as session:
        docs = session.scalars(
            select(RawDocumentRow).order_by(RawDocumentRow.fetched_at.desc()).limit(100)
        ).all()
    if not docs:
        st.warning("No news rows yet. Run: `indusradar collect-mock`")
    else:
        for d in docs:
            badge = " · mock" if d.is_mock else ""
            st.markdown(f"**{d.title}**{badge}")
            st.caption(f"{d.publisher} · {d.source_id} · tier {d.source_tier}")
            if d.summary:
                st.write(d.summary)
            st.write(d.url)
            st.divider()
