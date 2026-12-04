"""Minimal local viewer — report MD/PDF download; daily §2 market-core inline."""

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
from indusradar.jev.env_file import (
    DEFAULT_JEV_BASE_URL,
    DEFAULT_JEV_MODEL,
    ENV_JEV_API_KEY,
    ENV_JEV_BASE_URL,
    ENV_JEV_MODEL,
    open_env_in_editor,
    read_jev_env,
    upsert_env_keys,
)
from indusradar.reports.pdf import PdfError, discover_reports, ensure_pdf
from indusradar.settings import REPO_ROOT, clear_settings_cache, get_settings
from indusradar.viewer.market_core_panel import render_section2_market_core

st.set_page_config(page_title=BRAND, layout="wide")
st.title(BRAND)
st.caption(f"Local research assistant · v{__version__} · Reports")

settings = get_settings()
jev_env = read_jev_env()
jev_ready = bool(jev_env[ENV_JEV_API_KEY] or settings.jev_configured)

with st.expander(
    "Settings · Jev API key (.env)",
    expanded=not jev_ready,
):
    if jev_ready:
        st.success("JEV_API_KEY is set locally (value never shown).")
    else:
        st.warning(
            "JEV_API_KEY not configured. Collect / metrics still work; "
            "Jev Choice / Score / Noul soft-fail until you paste a key. "
            "Never commit `.env`."
        )
    with st.form("jev_env_form"):
        api_key = st.text_input(
            "JEV_API_KEY",
            value="",
            type="password",
            help="Paste your OpenCode console API key. Leave blank to keep the current value.",
        )
        base_url = st.text_input(
            "JEV_BASE_URL",
            value=jev_env.get(ENV_JEV_BASE_URL) or DEFAULT_JEV_BASE_URL,
            help="OpenCode Console SystemOne: https://opencode.ai/inference/systemone/v1/systemone",
        )
        model = st.text_input(
            "JEV_MODEL",
            value=jev_env.get(ENV_JEV_MODEL) or DEFAULT_JEV_MODEL,
            help="Console model id, e.g. jev-1.13-free or jev-1.14.",
        )
        submitted = st.form_submit_button("Save to local .env")
        if submitted:
            updates: dict[str, str] = {
                ENV_JEV_BASE_URL: (base_url or DEFAULT_JEV_BASE_URL).strip(),
                ENV_JEV_MODEL: (model or DEFAULT_JEV_MODEL).strip(),
            }
            if api_key.strip():
                updates[ENV_JEV_API_KEY] = api_key.strip()
            path = upsert_env_keys(updates)
            clear_settings_cache()
            st.success(f"Wrote {', '.join(updates)} → `{path}` (gitignored).")
            st.rerun()
    if st.button("Open .env in editor (Mac)"):
        ok, msg = open_env_in_editor()
        if ok:
            st.info(msg)
        else:
            st.error(msg)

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

_SECTION2 = re.compile(r"^##\s*2\.\s*市场核心数据.*$", re.M)
_NEXT_SECTION = re.compile(r"^##\s+(?!2\.\s*市场核心数据).+$", re.M)


def _split_daily_around_section2(md_text: str) -> tuple[str, str, str]:
    """Return (before_§2, §2_heading_line, after_§2) for in-report folding."""
    m2 = _SECTION2.search(md_text)
    if not m2:
        return md_text, "", ""
    before = md_text[: m2.start()].rstrip()
    rest = md_text[m2.start() :]
    # Find next ## after §2 heading
    after_heading = rest.split("\n", 1)
    heading = after_heading[0]
    body_and_rest = after_heading[1] if len(after_heading) > 1 else ""
    m_next = _NEXT_SECTION.search(body_and_rest)
    if m_next:
        after = body_and_rest[m_next.start() :].lstrip()
    else:
        after = ""
    return before, heading, after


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

    daily_match = re.fullmatch(r"daily-(\d{4}-\d{2}-\d{2})", art.stem)
    if daily_match and md_text:
        trade_date = date.fromisoformat(daily_match.group(1))
        before, _heading, after = _split_daily_around_section2(md_text)

        # One daily narrative: header → §2 visual market core → remaining chapters.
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
        # Weekly or daily without §2 marker — plain MD preview (weekly untouched).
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
