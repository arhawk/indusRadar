from pathlib import Path

from indusradar.config_loader import load_sources, load_watchlist

ROOT = Path(__file__).resolve().parents[1]


def test_load_watchlist():
    wl = load_watchlist(ROOT / "config" / "watchlist.yaml")
    equities = wl.enabled_equities()
    assert any(e.symbol == "NVDA" for e in equities)
    assert len(wl.entities) >= 1
    assert wl.investor_notes
    indices = wl.enabled_indices()
    assert any(i.id == "nasdaq_composite" and i.ticker == "^IXIC" for i in indices)
    assert any(i.id == "sox" and i.ticker == "^SOX" for i in indices)
    optical = next(i for i in indices if i.id == "cn_optical_module")
    assert optical.basket and optical.basket_method == "equal_weight"


def test_load_sources():
    src = load_sources(ROOT / "config" / "sources.example.yaml")
    ids = {s.source_id for s in src.sources}
    assert "mock_market" in ids
    assert "akshare_cn_daily" in ids
    assert "yahoo_chart_daily" in ids
    assert "eastmoney_kline_daily" in ids
    yf = next(s for s in src.sources if s.source_id == "yfinance_us_daily")
    assert "yahoo_chart_daily" in yf.fallback_source_ids
    assert "eastmoney_kline_daily" in yf.fallback_source_ids
    # Same Yahoo family = redundancy only; never labeled independent cross-validation.
    assert "Yahoo 体系备用" in (yf.notes or "")
    assert "不作独立交叉验证" in (yf.notes or "")
    chart = next(s for s in src.sources if s.source_id == "yahoo_chart_daily")
    assert "Yahoo 体系备用" in chart.name
    assert "非独立交叉验证" in (chart.notes or "")
    assert src.llm.get("provider") == "deepseek"
    assert "cninfo_filings" in ids
    assert "ccgp_tenders" in ids
    assert next(s for s in src.sources if s.source_id == "cninfo_filings").enabled
    assert next(s for s in src.sources if s.source_id == "ccgp_tenders").enabled
