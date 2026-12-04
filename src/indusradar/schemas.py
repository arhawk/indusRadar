"""Core Pydantic schemas for Phase 0 contracts."""

from __future__ import annotations

from datetime import date, datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

# Re-export Phase 1 unified bar metric contract.
from indusradar.market_quality import MarketBarMetric as MarketBarMetric  # noqa: F401


class EvidenceLevel(str, Enum):
    A = "A"
    B = "B"
    C = "C"
    D = "D"
    E = "E"


class MarketObservation(BaseModel):
    symbol: str
    display_name: str | None = None
    market: str
    trade_date: date
    timestamp: datetime | None = None
    timezone: str
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    pct_change: float | None = None
    volume: float | None = None
    turnover: float | None = None
    currency: str | None = None
    unit: str | None = None
    provider: str
    source_id: str
    source_url: str | None = None
    fetched_at: datetime
    is_delayed: bool = False
    is_partial: bool = False
    is_mock: bool = False
    # Quality trail (optional on raw bars; DailyMetric / MarketBarMetric is canonical).
    previous_close: float | None = None
    return_1d: float | None = None
    data_status: str | None = None
    constituent_coverage: float | None = None
    methodology_version: str | None = None


class MacroObservation(BaseModel):
    series_id: str
    name: str
    observation_date: date
    value: float
    unit: str
    frequency: str = "daily"
    provider: str
    source_id: str
    source_url: str | None = None
    fetched_at: datetime
    notes: str | None = None


class SourceRecord(BaseModel):
    source_id: str
    name: str
    source_category: str
    publisher: str | None = None
    trust_tier: EvidenceLevel | str = EvidenceLevel.C
    enabled: bool = True
    availability_status: str = "testing"
    base_url: str | None = None
    cost_tier: str = "free"
    requires_api_key: bool = False
    notes: str | None = None


class NewsDocument(BaseModel):
    title: str
    summary: str | None = None
    content_excerpt: str | None = None
    content: str | None = None  # extracted body text (Phase 2)
    url: str
    publisher: str
    author: str | None = None
    published_at: datetime | None = None
    fetched_at: datetime
    language: str | None = None
    source_id: str
    source_name: str | None = None
    source_tier: EvidenceLevel | str = EvidenceLevel.C
    source_category: str = "professional_media"
    document_type: str = "news"  # news | announcement | policy | tender
    entities: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    content_hash: str | None = None
    url_hash: str | None = None
    body_hash: str | None = None
    reprint_of_hash: str | None = None  # content_hash of canonical / earlier source
    raw_metadata: dict[str, Any] = Field(default_factory=dict)
    is_mock: bool = False


class Evidence(BaseModel):
    evidence_id: str
    level: EvidenceLevel
    source_id: str
    url: str | None = None
    excerpt: str | None = None
    published_at: datetime | None = None
    fetched_at: datetime | None = None


class Event(BaseModel):
    event_id: str
    title: str
    summary: str
    event_date: datetime | None = None
    published_at: datetime | None = None
    topics: list[str] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)
    industry_chain_stages: list[str] = Field(default_factory=list)
    direction: str = "uncertain"
    impact_horizon: str = "unknown"
    evidence_level: EvidenceLevel
    evidence: list[Evidence] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)


class IndustryHardObservation(BaseModel):
    """One verifiable industry hard-data point (or an honest NOT_AVAILABLE row)."""

    field_id: str
    observation_date: date
    product_spec: str | None = None
    value: float | None = None
    currency: str | None = None
    unit: str | None = None
    amount_type: str | None = None
    data_status: str  # available | partial | NOT_AVAILABLE | MISSING
    quote_quality: str | None = None
    source_id: str
    source_url: str | None = None
    source_name: str | None = None
    record_key: str
    evidence_grade: str | None = None
    title: str | None = None
    notes: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    fetched_at: datetime
    is_mock: bool = False


class DailyReport(BaseModel):
    report_id: str
    trade_date: date
    status: str = "draft"  # draft | reviewed | published
    title: str
    summary: str | None = None
    market_as_of: dict[str, Any] = Field(default_factory=dict)
    sections: dict[str, Any] = Field(default_factory=dict)
    market_core_viz: dict[str, Any] = Field(default_factory=dict)
    missing_fields: list[str] = Field(default_factory=list)
    evidence_index: list[Evidence] = Field(default_factory=list)
    generated_at: datetime
    model_name: str | None = None
    prompt_version: str | None = None


class WeeklyReport(BaseModel):
    report_id: str
    week_id: str
    status: str = "draft"
    title: str
    summary: str | None = None
    sections: dict[str, Any] = Field(default_factory=dict)
    missing_fields: list[str] = Field(default_factory=list)
    evidence_index: list[Evidence] = Field(default_factory=list)
    generated_at: datetime
    model_name: str | None = None
    prompt_version: str | None = None


class DoctorCheck(BaseModel):
    name: str
    ok: bool
    detail: str


class DoctorReport(BaseModel):
    brand: str
    ok: bool
    checks: list[DoctorCheck]
