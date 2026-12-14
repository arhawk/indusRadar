"""Unit tests for close-price fallback parsers (no network)."""

from datetime import date
from unittest.mock import MagicMock

import httpx
import pytest

from indusradar.collectors.eastmoney_kline import (
    EastMoneyKlineCollector,
    _parse_kline,
)
from indusradar.collectors.yahoo_chart import _num
from indusradar.config_loader import WatchlistConfig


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


def test_eastmoney_circuit_opens_on_transport_failures(monkeypatch: pytest.MonkeyPatch):
    """Two consecutive disconnects → skip remaining symbols (no pipeline stall)."""
    calls = {"n": 0}

    class _BoomClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, *args, **kwargs):
            calls["n"] += 1
            raise httpx.RemoteProtocolError("Server disconnected")

    monkeypatch.setattr(
        "indusradar.collectors.eastmoney_kline.httpx.Client",
        lambda *a, **k: _BoomClient(),
    )
    monkeypatch.setattr("indusradar.collectors.eastmoney_kline.time.sleep", lambda *_: None)

    cfg = WatchlistConfig(
        markets={
            "equities": [
                {"symbol": "NVDA", "name": "NVIDIA", "market": "US", "enabled": True},
                {"symbol": "AMD", "name": "AMD", "market": "US", "enabled": True},
                {"symbol": "AVGO", "name": "Broadcom", "market": "US", "enabled": True},
            ],
            "indices": [
                {"id": "sox", "name": "SOX", "market": "US", "enabled": True},
            ],
        }
    )
    coll = EastMoneyKlineCollector()
    rows = coll.collect(date(2026, 12, 1), date(2026, 12, 10), cfg)
    assert rows == []
    assert coll.last_skip_reason and "circuit_open" in coll.last_skip_reason
    # 2 symbols × (1 try + 1 retry) = 4 gets, then circuit opens (no 3rd/4th symbol).
    assert calls["n"] == 4
    assert coll.last_attempted == 2
