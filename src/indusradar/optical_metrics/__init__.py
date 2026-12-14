"""Optical-module hard metrics: quotes, CapEx, 1.6T orders, cut/delay windows."""

from __future__ import annotations

from indusradar.optical_metrics.capex_calc import extract_capex_from_text, upsert_capex_rows
from indusradar.optical_metrics.config import OpticalMetricsConfig, load_optical_metrics_config
from indusradar.optical_metrics.cut_order_windows import cut_order_window_slot
from indusradar.optical_metrics.orders_1p6t import orders_1p6t_slot
from indusradar.optical_metrics.pipeline import compute_optical_metrics
from indusradar.optical_metrics.quality import QualityReport
from indusradar.optical_metrics.quote_calc import (
    group_quote_stats,
    parse_optical_quotes_from_text,
    upsert_optical_prices,
)

__all__ = [
    "OpticalMetricsConfig",
    "QualityReport",
    "load_optical_metrics_config",
    "compute_optical_metrics",
    "parse_optical_quotes_from_text",
    "group_quote_stats",
    "upsert_optical_prices",
    "extract_capex_from_text",
    "upsert_capex_rows",
    "cut_order_window_slot",
    "orders_1p6t_slot",
]
