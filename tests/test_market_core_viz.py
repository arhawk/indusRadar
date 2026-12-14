"""Smoke tests for daily market-core viz display helpers."""

from indusradar.reports.market_core_viz import (
    DATA_SHORT,
    _fmt_pct,
    _fmt_yield,
    collect_missing_from_viz,
)
from indusradar.viewer import app as viewer_app


def test_data_short_constant():
    assert DATA_SHORT == "数据不足"


def test_macro_yield_fmt_uses_percent_sign():
    assert _fmt_pct(4.82) == "4.82%"
    assert _fmt_pct(-0.03, signed=True) == "-0.03%"
    text = _fmt_yield(
        {
            "status": "ok",
            "label": "美债2Y",
            "value": 4.82,
            "unit": "percent",
            "asof": "2026-12-11",
            "provider": "yfinance_proxy",
            "day_change": -0.03,
            "week_change": -0.012,
        }
    )
    assert "4.82%" in text
    assert "percent" not in text
    assert "日变动=-0.03%" in text
    assert "周变动=-0.01%" in text


def test_daily_md_splits_around_section2():
    md = (
        "# title\n\n## 摘要\nok\n\n"
        "## 1. 当日核心结论（1句话量化）\n- a\n\n"
        "## 2. 市场核心数据（必填）\n- **纳指**：x\n\n"
        "## 3. 产业当日真实数据（硬核落地）\n- b\n"
    )
    before, heading, after = viewer_app._split_daily_around_section2(md)
    assert "1. 当日核心结论" in before
    assert heading.startswith("## 2. 市场核心数据")
    assert after.startswith("## 3. 产业当日真实数据")
    assert "纳指" not in after


def test_collect_missing_from_empty_viz():
    viz = {
        "regions": {
            "全球市场与核心标的": {
                "纳指": {"status": "unavailable"},
                "英伟达": {"status": "unavailable"},
            },
            "AI算力板块情绪": {"data_status": "unavailable"},
            "宏观指标": {
                "美债2Y": {"status": "数据不足"},
                "美债10Y": {"status": "数据不足"},
                "美元指数": {"status": "数据不足"},
                "history_status": "数据不足",
            },
            "A股与海外半导体市场": {"status": "数据不足", "bars": []},
            "自建产业指数": {
                "光模块指数": {"data_status": "unavailable"},
                "AI算力指数": {"data_status": "unavailable"},
            },
            "北向资金": {"net_status": "missing", "data_status": "missing"},
        }
    }
    missing = collect_missing_from_viz(viz)
    assert "纳指" in missing
    assert "AI算力指数" in missing
    assert "北向净流入/流出" in missing
