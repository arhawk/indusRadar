"""Daily report §2 market-core rendering (in-body, not a detached panel)."""

from __future__ import annotations

import html
from datetime import date
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

from indusradar.reports.market_core_viz import DATA_SHORT, build_market_core_viz
from indusradar.settings import Settings

_UP = "#e15554"
_DOWN = "#21a366"
_NEUTRAL = "#546e7a"
_LEVEL_COLOR = {"强": _UP, "中": "#f9a825", "弱": _DOWN}

# Compact Altair sizes — readable but not full-bleed dashboards.
_CHART_WIDTH = 440
_YIELD_HEIGHT = 148
_CONST_ROW_H = 26
_CONST_MIN_H = 72


def _show_chart(chart: alt.Chart) -> None:
    """Render chart at fixed compact width (not stretched to full container)."""
    chart = (
        chart.configure_axis(labelFontSize=10, titleFontSize=11, labelLimit=90)
        .configure_legend(labelFontSize=10, titleFontSize=11, orient="bottom")
        .configure_title(fontSize=12, anchor="start")
        .configure_view(strokeWidth=0)
    )
    # Place in a narrow column so wide layouts don't inflate the plot.
    col, _ = st.columns([0.62, 0.38])
    with col:
        st.altair_chart(chart, use_container_width=True)


def render_section2_market_core(
    session: Any,
    trade_date: date,
    *,
    settings: Settings,
    viz: dict[str, Any] | None = None,
) -> None:
    """Render daily §2 (市场核心数据) as part of the report body."""
    payload = viz or build_market_core_viz(session, trade_date, settings=settings)
    regions = payload.get("regions") or {}
    st.markdown("## 2. 市场核心数据（必填）")
    st.caption(
        f"交易日 {payload.get('trade_date', trade_date.isoformat())} · "
        "仅展示已采集/确定性计算数据；缺失显示为数据不足"
    )

    _region_global(regions.get("全球市场与核心标的") or {})
    st.divider()
    _region_sentiment(regions.get("AI算力板块情绪") or {})
    st.divider()
    _region_macro(regions.get("宏观指标") or {})
    st.divider()
    _region_semi(
        regions.get("中美半导体指数对照")
        or regions.get("A股与海外半导体市场")  # legacy sidecar key
        or {}
    )
    st.divider()
    _region_indices(regions.get("自建产业指数") or {})
    st.divider()
    _region_north(regions.get("北向资金") or {})


# Back-compat alias (prefer render_section2_market_core).
render_market_core_panel = render_section2_market_core


def _metric_pct(label: str, pct: float | None, *, suffix: str = "") -> None:
    if pct is None:
        st.metric(label, DATA_SHORT)
        return
    color_hint = "normal"
    st.metric(label, f"{pct:+.2f}%{suffix}", delta=f"{pct:+.2f}%", delta_color=color_hint)


def _pct_html(pct: float | None) -> str:
    if pct is None:
        return DATA_SHORT
    color = _UP if pct > 0 else (_DOWN if pct < 0 else _NEUTRAL)
    return f"<span style='color:{color};font-weight:600'>{pct:+.2f}%</span>"


def _region_global(block: dict[str, Any]) -> None:
    st.markdown("### 全球市场与核心标的")
    c1, c2 = st.columns(2)
    nasdaq = block.get("纳指") or {}
    nvda = block.get("英伟达") or {}
    with c1:
        st.markdown("**纳指**")
        if nasdaq.get("status") != "ok":
            st.info(DATA_SHORT)
        else:
            st.metric("收盘", f"{nasdaq['close']:,.2f}")
            st.markdown(_pct_html(nasdaq.get("pct_change")), unsafe_allow_html=True)
            st.caption(
                f"{nasdaq.get('provider')} · {nasdaq.get('trade_date')} · {nasdaq.get('timezone')}"
            )
    with c2:
        st.markdown("**英伟达**")
        if nvda.get("status") != "ok":
            st.info(DATA_SHORT)
        else:
            st.metric("收盘", f"{nvda['close']:,.2f}")
            prev = nvda.get("prev_close")
            st.caption(f"昨收 {prev:,.2f}" if prev is not None else f"昨收 {DATA_SHORT}")
            st.markdown(_pct_html(nvda.get("pct_change")), unsafe_allow_html=True)
            st.caption(
                f"{nvda.get('provider')} · {nvda.get('trade_date')} · {nvda.get('timezone')}"
            )


def _region_sentiment(block: dict[str, Any]) -> None:
    st.markdown("### AI 算力板块情绪")
    label = block.get("label") or "AI算力代表股样本情绪"
    st.caption(label)
    data_status = block.get("data_status")
    if data_status == "unavailable" or block.get("level") is None:
        st.info(DATA_SHORT)
        return
    if data_status == "partial":
        st.warning("partial：有效样本不足配置阈值，等级仅供参考，不作全行业情绪断言")
    level = block.get("level") or DATA_SHORT
    color = _LEVEL_COLOR.get(level, _NEUTRAL)
    c1, c2, c3 = st.columns(3)
    with c1:
        st.markdown(
            f"<div style='font-size:2rem;font-weight:700;color:{color}'>{level}</div>"
            "<div style='color:#666'>情绪等级（样本中位启发式，非单票推断）</div>",
            unsafe_allow_html=True,
        )
    with c2:
        med = block.get("median_pct")
        st.metric("样本中位涨跌幅", f"{med:+.2f}%" if med is not None else DATA_SHORT)
    with c3:
        ratio = block.get("advance_ratio")
        valid_n = block.get("valid_n")
        sample_n = block.get("sample_n")
        adv = block.get("advance_n")
        st.metric(
            "上涨家数比",
            f"{adv}/{valid_n} ({ratio:.0%})" if ratio is not None else DATA_SHORT,
        )
        st.caption(f"valid {valid_n}/{sample_n} · status={data_status}")


def _region_macro(block: dict[str, Any]) -> None:
    st.markdown("### 宏观指标")
    y2 = block.get("美债2Y") or {}
    y10 = block.get("美债10Y") or {}
    dollar = block.get("美元指数") or {}
    c1, c2, c3 = st.columns(3)
    with c1:
        _macro_card(y2, "美债 2Y")
    with c2:
        _macro_card(y10, "美债 10Y")
    with c3:
        if dollar.get("status") != "ok":
            st.markdown("**美元指数**")
            st.info(DATA_SHORT)
        else:
            st.markdown("**美元指数**")
            value = dollar["value"]
            st.metric("点位", f"{value:.2f}")
            day = dollar.get("day_change")
            if day is not None and value:
                st.caption(f"日变动 {day:+.2f} ({day / value * 100:+.2f}%)")
            elif day is not None:
                st.caption(f"日变动 {day:+.2f}")
            else:
                st.caption(f"日变动 {DATA_SHORT}")
            st.caption(dollar.get("口径") or "")
            st.caption(f"asof {dollar.get('asof')} · {dollar.get('provider')}")

    history = block.get("yield_history") or []
    if not history or block.get("history_status") != "ok":
        st.info(f"美债收益率历史：{DATA_SHORT}")
        return
    df = pd.DataFrame(history)
    chart = (
        alt.Chart(df)
        .mark_line(point=False, strokeWidth=1.5)
        .encode(
            x=alt.X("observation_date:T", title=None),
            y=alt.Y("value:Q", title="%", scale=alt.Scale(zero=False)),
            color=alt.Color("label:N", title=""),
            tooltip=["observation_date:T", "label:N", "value:Q", "provider:N"],
        )
        .properties(
            width=_CHART_WIDTH,
            height=_YIELD_HEIGHT,
            title="美债 2Y / 10Y（真实历史）",
        )
    )
    _show_chart(chart)


def _macro_card(pack: dict[str, Any], title: str) -> None:
    st.markdown(f"**{title}**")
    if pack.get("status") != "ok":
        st.info(DATA_SHORT)
        return
    # Yields are percent points — show as 4.82% (not "4.8200 percent").
    st.metric("当前", f"{pack['value']:.2f}%")
    day = pack.get("day_change")
    week = pack.get("week_change")
    st.caption(f"日变动 {day:+.2f}%" if day is not None else f"日变动 {DATA_SHORT}")
    st.caption(f"周变动 {week:+.2f}%" if week is not None else f"周变动 {DATA_SHORT}")
    st.caption(f"asof {pack.get('asof')} · {pack.get('provider')}")


def _diverging_pct_rows_html(rows: list[dict[str, Any]], *, title: str = "") -> str:
    """Diverging zero-centered bars: label | track+bar | pct (CN red-up / green-down)."""
    valid = [r for r in rows if r.get("pct_change") is not None]
    if not valid:
        return ""
    max_abs = max(abs(float(r["pct_change"])) for r in valid) or 1.0
    row_html: list[str] = []
    for r in valid:
        pct = float(r["pct_change"])
        up = pct >= 0
        color = _UP if up else _DOWN
        # Fill fraction of the half-track (max abs → full half).
        width_pct = min(50.0, abs(pct) / max_abs * 50.0)
        label = html.escape(str(r.get("label") or ""))
        meta_bits: list[str] = []
        if r.get("close") is not None:
            try:
                meta_bits.append(f"{float(r['close']):,.4g}")
            except (TypeError, ValueError):
                pass
        if r.get("market"):
            meta_bits.append(str(r["market"]))
        if r.get("trade_date"):
            meta_bits.append(str(r["trade_date"]))
        meta_line = ""
        if meta_bits:
            meta = html.escape(" · ".join(meta_bits))
            meta_line = (
                f'<div style="font-size:11px;color:#8a8a8a;margin-top:2px;">{meta}</div>'
            )
        side = (
            f"left:50%;width:{width_pct:.2f}%"
            if up
            else f"right:50%;width:{width_pct:.2f}%"
        )
        row_html.append(
            '<div style="display:grid;grid-template-columns:150px 1fr 64px;'
            'gap:10px;align-items:center;margin:8px 0;">'
            '<div style="min-width:0;">'
            f'<div style="font-size:13px;font-weight:600;color:#e8e8e8;'
            f'white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">{label}</div>'
            f"{meta_line}"
            "</div>"
            '<div style="position:relative;height:14px;background:#2a2a2a;'
            'border-radius:999px;overflow:hidden;">'
            '<div style="position:absolute;left:50%;top:0;bottom:0;width:1px;'
            'background:#555;"></div>'
            f'<div style="position:absolute;top:0;bottom:0;{side};'
            f'background:{color};border-radius:999px;"></div>'
            "</div>"
            f'<div style="text-align:right;font-size:13px;font-weight:700;color:{color};'
            f'font-variant-numeric:tabular-nums;">{pct:+.2f}%</div>'
            "</div>"
        )
    head = ""
    if title:
        head = (
            f'<div style="font-size:13px;font-weight:600;color:#e8e8e8;'
            f'margin-bottom:4px;">{html.escape(title)}</div>'
        )
    legend = (
        '<div style="display:flex;gap:16px;justify-content:center;margin-top:10px;'
        'font-size:12px;color:#9a9a9a;">'
        f'<span><span style="display:inline-block;width:8px;height:8px;border-radius:50%;'
        f'background:{_UP};margin-right:6px;vertical-align:middle;"></span>上涨</span>'
        f'<span><span style="display:inline-block;width:8px;height:8px;border-radius:50%;'
        f'background:{_DOWN};margin-right:6px;vertical-align:middle;"></span>下跌</span>'
        "</div>"
    )
    return (
        '<div style="max-width:560px;padding:12px 14px;border-radius:12px;'
        'background:#141414;border:1px solid #2a2a2a;">'
        f"{head}{''.join(row_html)}{legend}</div>"
    )


def _region_semi(block: dict[str, Any]) -> None:
    st.markdown("### 中美半导体指数对照")
    st.caption(block.get("note") or "")
    bars = block.get("bars") or []
    rows = [b for b in bars if b.get("pct_change") is not None]
    if not rows:
        st.info(DATA_SHORT)
        return
    # Prefer SEMI_CROSS order; fall back to pct-desc if order missing.
    chart_html = _diverging_pct_rows_html(rows, title="不同标的 · 单日涨跌幅")
    st.markdown(chart_html, unsafe_allow_html=True)
    # Missing rows still listed so 数据不足 is visible for absent tickers.
    missing = [b for b in bars if b.get("pct_change") is None]
    if missing:
        st.caption(
            "缺失: " + "、".join(str(b.get("label") or "?") for b in missing)
        )


def _region_indices(block: dict[str, Any]) -> None:
    st.markdown("### 自建产业指数")
    c1, c2 = st.columns(2)
    with c1:
        _index_card(block.get("光模块指数") or {})
    with c2:
        _index_card(block.get("AI算力指数") or {})


def _index_card(idx: dict[str, Any]) -> None:
    name = idx.get("name") or "指数"
    st.markdown(f"**{name}**")
    st.caption(idx.get("label") or "")
    data_status = idx.get("data_status")
    if data_status == "unavailable":
        st.info(DATA_SHORT)
        return
    if data_status == "partial":
        st.warning("partial：部分成分缺失，已展示可得字段，未补造假柱")
    level = idx.get("level")
    pct = idx.get("pct_change")
    m1, m2 = st.columns(2)
    with m1:
        st.metric("点位", f"{level:,.2f}" if level is not None else DATA_SHORT)
    with m2:
        st.metric("等权收益", f"{pct:+.2f}%" if pct is not None else DATA_SHORT)
    st.caption(f"status={data_status} · {idx.get('method') or ''}")
    constituents = [
        c for c in (idx.get("constituents") or []) if c.get("pct_change") is not None
    ]
    missing = [
        c for c in (idx.get("constituents") or []) if c.get("pct_change") is None
    ]
    if not constituents:
        st.info(DATA_SHORT)
        return
    df = pd.DataFrame(
        {
            "name": [f"{c['symbol']} {c.get('name') or ''}".strip() for c in constituents],
            "pct": [c["pct_change"] for c in constituents],
        }
    )
    chart = (
        alt.Chart(df)
        .mark_bar(size=12)
        .encode(
            x=alt.X("pct:Q", title="涨跌幅%"),
            y=alt.Y("name:N", sort="-x", title=""),
            color=alt.condition(
                alt.datum.pct >= 0,
                alt.value(_UP),
                alt.value(_DOWN),
            ),
            tooltip=["name", "pct"],
        )
        .properties(
            width=int(_CHART_WIDTH * 0.85),
            height=max(_CONST_MIN_H, _CONST_ROW_H * len(df)),
        )
    )
    # Already inside a half-width column — don't nest another shrink column.
    chart = (
        chart.configure_axis(labelFontSize=10, titleFontSize=11, labelLimit=100)
        .configure_title(fontSize=12, anchor="start")
        .configure_view(strokeWidth=0)
    )
    st.altair_chart(chart, use_container_width=True)
    if missing:
        st.caption("缺失成分（不造假柱）：" + ", ".join(c["symbol"] for c in missing))


def _region_north(block: dict[str, Any]) -> None:
    st.markdown("### 北向资金")
    if block.get("data_status") == "missing" or block.get("status") == DATA_SHORT:
        st.info(DATA_SHORT)
        return
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        net_status = block.get("net_status")
        if net_status in {"suspended", "NOT_DISCLOSED"}:
            st.metric("净买入", "停披/未披露")
        elif net_status == "available" and block.get("net_yi") is not None:
            st.metric("净买入(亿)", f"{block['net_yi']:+.2f}")
        else:
            st.metric("净买入", DATA_SHORT)
        st.caption(f"net_status={net_status} · disclosure={block.get('disclosure')}")
    with c2:
        v = block.get("north_deal_yi")
        st.metric("北向成交额(亿)", f"{v:.2f}" if v is not None else DATA_SHORT)
    with c3:
        v = block.get("sh_deal_yi")
        st.metric("沪股通(亿)", f"{v:.2f}" if v is not None else DATA_SHORT)
    with c4:
        v = block.get("sz_deal_yi")
        st.metric("深股通(亿)", f"{v:.2f}" if v is not None else DATA_SHORT)
    st.caption(
        f"{block.get('provider') or ''} asof {block.get('asof') or ''} · "
        "不以成交额估算净流入"
    )
