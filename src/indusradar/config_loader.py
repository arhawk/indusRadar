"""Load and lightly validate YAML configuration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class EquityConfig(BaseModel):
    symbol: str
    name: str
    market: str
    enabled: bool = True


class IndexConfig(BaseModel):
    id: str
    name: str
    ticker: str = ""
    market: str
    enabled: bool = False
    note: str | None = None
    basket: list[str] = Field(default_factory=list)
    basket_method: str | None = None  # equal_weight | equal_weight_returns
    base_level: float | None = None

    def yahoo_ticker(self) -> str | None:
        t = (self.ticker or "").strip()
        return t or None


class AiSentimentConfig(BaseModel):
    id: str = "ai_compute_sample"
    label: str = "AI算力代表股样本情绪"
    market: str = "US"
    symbols: list[str] = Field(default_factory=list)
    min_valid_n: int = 4
    thresholds: dict[str, float] = Field(
        default_factory=lambda: {"strong_gt": 1.0, "weak_lt": -1.0}
    )
    note: str | None = None


class AiIndexConfig(BaseModel):
    id: str = "us_ai_compute"
    name: str = "AI算力自建等权指数"
    market: str = "US"
    constituents: list[str] = Field(default_factory=list)
    method: str = "equal_weight_returns"
    base_level: float = 100.0
    note: str | None = None


class MarketCoreConfig(BaseModel):
    ai_sentiment: AiSentimentConfig = Field(default_factory=AiSentimentConfig)
    ai_index: AiIndexConfig = Field(default_factory=AiIndexConfig)


class EntityConfig(BaseModel):
    name: str
    entity_type: str = "unknown"
    aliases: list[str] = Field(default_factory=list)
    ticker: str = ""
    tracking_mode: str = "news_only"
    enabled: bool = True
    note: str | None = None
    # Optional research frame (daily §4) — empty → NOT_AVAILABLE; never invent.
    chain_position: str | None = None
    products: list[str] = Field(default_factory=list)
    research_logic: str | None = None
    demand_drivers: list[str] = Field(default_factory=list)
    core_risks: list[str] = Field(default_factory=list)
    research_hypothesis: str | None = None


class TopicConfig(BaseModel):
    id: str
    name: str
    keywords: list[str] = Field(default_factory=list)


class WatchlistConfig(BaseModel):
    market_data_policy: dict[str, Any] = Field(default_factory=dict)
    market_core: MarketCoreConfig = Field(default_factory=MarketCoreConfig)
    markets: dict[str, Any] = Field(default_factory=dict)
    entities: list[EntityConfig] = Field(default_factory=list)
    topics: list[TopicConfig] = Field(default_factory=list)
    investor_notes: list[dict[str, Any]] = Field(default_factory=list)

    def enabled_equities(self) -> list[EquityConfig]:
        raw = (self.markets or {}).get("equities") or []
        return [EquityConfig.model_validate(item) for item in raw if item.get("enabled", True)]

    def enabled_indices(self) -> list[IndexConfig]:
        raw = (self.markets or {}).get("indices") or []
        return [IndexConfig.model_validate(item) for item in raw if item.get("enabled", False)]


class SourceConfig(BaseModel):
    source_id: str
    name: str
    source_category: str | None = None
    source_type: str | None = None
    publisher: str | None = None
    access_method: str | None = None
    base_url: str = ""
    cost_tier: str = "free"
    requires_api_key: bool = False
    trust_tier: str = "C"
    evidence_tier_default: str = "C"
    availability_status: str = "testing"
    enabled: bool = False
    fallback_source_ids: list[str] = Field(default_factory=list)
    rate_limit_per_minute: int = 10
    language: str | None = None
    coverage: list[str] = Field(default_factory=list)
    notes: str | None = None


class SourcesFile(BaseModel):
    llm: dict[str, Any] = Field(default_factory=dict)
    schedule: dict[str, Any] = Field(default_factory=dict)
    sources: list[SourceConfig] = Field(default_factory=list)


def _load_yaml(path: Path | str) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Config not found: {p}")
    with p.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Config root must be a mapping: {p}")
    return data


def load_watchlist(path: Path | str) -> WatchlistConfig:
    return WatchlistConfig.model_validate(_load_yaml(path))


def load_sources(path: Path | str) -> SourcesFile:
    return SourcesFile.model_validate(_load_yaml(path))
