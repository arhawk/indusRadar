"""Load optical_metrics.yaml."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from indusradar.settings import REPO_ROOT, get_settings


class AttemptedSource(BaseModel):
    name: str
    url: str
    note: str = ""


class QuoteConfig(BaseModel):
    field_id: str = "optical_800g_quote"
    product_hints: list[str] = Field(default_factory=lambda: ["800G"])
    group_keys: list[str] = Field(
        default_factory=lambda: [
            "product_spec",
            "channel",
            "volume_bucket",
            "currency",
            "region",
            "trade_terms",
        ]
    )
    channels: list[str] = Field(default_factory=lambda: ["spot", "contract", "asp_press", "unknown"])
    volume_buckets: list[str] = Field(
        default_factory=lambda: ["sample", "volume", "unknown"]
    )
    expected_sources: list[str] = Field(default_factory=lambda: ["optical_quote", "rss_news"])
    attempted_sources: list[AttemptedSource] = Field(default_factory=list)


class CapexCompany(BaseModel):
    ticker: str
    name: str


class CapexConfig(BaseModel):
    companies: list[CapexCompany] = Field(default_factory=list)
    metric_kinds: list[str] = Field(
        default_factory=lambda: ["total_capex", "ai_capex", "guidance_total", "guidance_ai"]
    )
    currency_default: str = "USD"
    unit_default: str = "USD_billions"
    expected_sources: list[str] = Field(default_factory=lambda: ["sec_edgar", "company_ir"])
    require_explicit_scale: bool = True
    capex_lookback_days: int = 550
    default_definition: str = (
        "cash capital expenditures (PPE); finance leases unknown unless disclosed"
    )


class OrdersConfig(BaseModel):
    keywords: list[str] = Field(default_factory=lambda: ["1.6T", "1.6t"])
    product_route_keywords: list[str] = Field(default_factory=list)
    stage_keywords: list[str] = Field(default_factory=list)
    company_keywords: list[str] = Field(default_factory=list)
    event_types: list[str] = Field(
        default_factory=lambda: ["ORDER", "CONTRACT", "BID_WINNING", "CUSTOMER_VALIDATION"]
    )
    topics: list[str] = Field(
        default_factory=lambda: ["OPTICAL_MODULE", "OPTICAL_CHIP", "optical"]
    )
    amount_required_for_sum: bool = True
    expected_sources: list[str] = Field(
        default_factory=lambda: ["rss_news", "cninfo_filings", "company_ir", "sec_edgar"]
    )
    lookback_days: int = 14


class CutOrderConfig(BaseModel):
    event_types: list[str] = Field(default_factory=lambda: ["CUT_ORDER", "DELAY"])
    windows_hours: list[int] = Field(default_factory=lambda: [24, 168, 720])
    incomplete_status: str = "PARTIAL"
    keywords: list[str] = Field(
        default_factory=lambda: ["砍单", "cut order", "延期", "delay", "push out"]
    )
    expected_sources: list[str] = Field(
        default_factory=lambda: [
            "rss_news",
            "cninfo_filings",
            "sec_edgar",
            "company_ir",
            "official_policy",
        ]
    )


class IrFeed(BaseModel):
    ticker: str
    name: str
    url: str


class CompanyIrConfig(BaseModel):
    feeds: list[IrFeed] = Field(default_factory=list)


class SecExcerptConfig(BaseModel):
    max_chars: int = 20000
    prefer_keywords: list[str] = Field(default_factory=list)


class OpticalMetricsConfig(BaseModel):
    methodology_version: str = "1.3"
    quote: QuoteConfig = Field(default_factory=QuoteConfig)
    capex: CapexConfig = Field(default_factory=CapexConfig)
    orders_1p6t: OrdersConfig = Field(default_factory=OrdersConfig)
    cut_order: CutOrderConfig = Field(default_factory=CutOrderConfig)
    company_ir: CompanyIrConfig = Field(default_factory=CompanyIrConfig)
    sec_excerpt: SecExcerptConfig = Field(default_factory=SecExcerptConfig)


def load_optical_metrics_config(path: str | Path | None = None) -> OpticalMetricsConfig:
    cfg_path = Path(path or get_settings().optical_metrics_path)
    if not cfg_path.is_file():
        cfg_path = REPO_ROOT / "config" / "optical_metrics.yaml"
    if not cfg_path.is_file():
        return OpticalMetricsConfig()
    raw: dict[str, Any] = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    return OpticalMetricsConfig.model_validate(raw)


@lru_cache
def cached_optical_metrics_config() -> OpticalMetricsConfig:
    return load_optical_metrics_config()
