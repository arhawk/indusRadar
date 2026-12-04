"""Unit tests for close-price fallback parsers (no network)."""

from datetime import date

from indusradar.collectors.eastmoney_kline import _parse_kline
from indusradar.collectors.yahoo_chart import _num


def test_eastmoney_kline_parse_us_bar():
    row = _parse_kline(
        "2026-12-03,455.000,469.170,473.928,454.440,8347802,3892700448.000,4.28,3.02,13.750,0.00"
    )
    assert row is not None
    day, fields = row
    assert day == date(2026, 12, 3)
    assert fields["open"] == 455.0
    assert fields["close"] == 469.17
    assert fields["high"] == 473.928
    assert fields["low"] == 454.44
    assert fields["pct_change"] == 3.02


def test_eastmoney_kline_parse_rejects_empty_close():
    assert _parse_kline("2026-12-03,100,,,99,1000") is None
    assert _parse_kline("bad") is None


def test_yahoo_chart_num_skips_nan():
    assert _num(150.5) == 150.5
    assert _num(None) is None
    assert _num(float("nan")) is None
    assert _num("nope") is None
