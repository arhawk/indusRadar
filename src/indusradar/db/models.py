"""SQLAlchemy ORM models for market, macro, news, events, metrics, reports."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, Float, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class MarketObservationRow(Base):
    __tablename__ = "market_observations"
    __table_args__ = (
        UniqueConstraint("symbol", "market", "trade_date", "provider", name="uq_market_obs"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(128))
    market: Mapped[str] = mapped_column(String(8), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    open: Mapped[float | None] = mapped_column(Float)
    high: Mapped[float | None] = mapped_column(Float)
    low: Mapped[float | None] = mapped_column(Float)
    close: Mapped[float | None] = mapped_column(Float)
    previous_close: Mapped[float | None] = mapped_column(Float)
    return_1d: Mapped[float | None] = mapped_column(Float)
    pct_change: Mapped[float | None] = mapped_column(Float)
    volume: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(8))
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(512))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_delayed: Mapped[bool] = mapped_column(Boolean, default=False)
    is_partial: Mapped[bool] = mapped_column(Boolean, default=False)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    data_status: Mapped[str | None] = mapped_column(String(32))
    # available | partial | unavailable (raw bar quality; metrics is canonical)
    constituent_coverage: Mapped[float | None] = mapped_column(Float)
    methodology_version: Mapped[str | None] = mapped_column(String(32))


class MacroObservationRow(Base):
    __tablename__ = "macro_observations"
    __table_args__ = (
        UniqueConstraint("series_id", "observation_date", "provider", name="uq_macro_obs"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    series_id: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    observation_date: Mapped[date] = mapped_column(Date, nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    unit: Mapped[str] = mapped_column(String(64), nullable=False)
    frequency: Mapped[str] = mapped_column(String(32), default="daily")
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(512))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)


class EventRow(Base):
    """Event library row (architecture master §10.4)."""

    __tablename__ = "events"
    __table_args__ = (UniqueConstraint("event_id", name="uq_event_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    event_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    topics_json: Mapped[str] = mapped_column(Text, default="[]")
    entities_json: Mapped[str] = mapped_column(Text, default="[]")
    direction: Mapped[str] = mapped_column(String(32), default="uncertain")
    impact_horizon: Mapped[str] = mapped_column(String(32), default="unknown")
    evidence_level: Mapped[str] = mapped_column(String(8), nullable=False)
    evidence_json: Mapped[str] = mapped_column(Text, default="[]")
    open_questions_json: Mapped[str] = mapped_column(Text, default="[]")
    model_name: Mapped[str | None] = mapped_column(String(128))
    prompt_version: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    quality_flags_json: Mapped[str] = mapped_column(Text, default="[]")
    # Phase 4 event-library fields (master §10.4)
    event_type: Mapped[str | None] = mapped_column(String(64))
    primary_topic: Mapped[str | None] = mapped_column(String(64))
    event_status: Mapped[str | None] = mapped_column(String(32))
    evidence_grade: Mapped[str | None] = mapped_column(String(8))
    evidence_completeness: Mapped[str | None] = mapped_column(String(8))
    impact_level: Mapped[str | None] = mapped_column(String(8))
    impact_direction: Mapped[str | None] = mapped_column(String(32))
    importance_score: Mapped[float | None] = mapped_column(Float)
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cluster_key: Mapped[str | None] = mapped_column(String(128))
    jev_summary_json: Mapped[str] = mapped_column(Text, default="{}")
    gpt_upgraded: Mapped[bool] = mapped_column(Boolean, default=False)


class DailyMetricRow(Base):
    __tablename__ = "daily_metrics"
    __table_args__ = (
        UniqueConstraint("symbol", "market", "trade_date", name="uq_daily_metric"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    market: Mapped[str] = mapped_column(String(8), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    close: Mapped[float | None] = mapped_column(Float)
    previous_close: Mapped[float | None] = mapped_column(Float)
    return_1d: Mapped[float | None] = mapped_column(Float)  # decimal return, e.g. 0.0123
    pct_change_1d: Mapped[float | None] = mapped_column(Float)  # percent, e.g. 1.23
    pct_change_5d: Mapped[float | None] = mapped_column(Float)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str | None] = mapped_column(String(64))
    is_partial: Mapped[bool] = mapped_column(Boolean, default=False)
    data_status: Mapped[str] = mapped_column(String(32), default="available")
    # available | partial | unavailable
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class BoardSentimentRow(Base):
    """Persisted sample-board sentiment (e.g. AI compute equity sample)."""

    __tablename__ = "board_sentiment"
    __table_args__ = (
        UniqueConstraint("board_id", "trade_date", name="uq_board_sentiment"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    board_id: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    as_of: Mapped[date] = mapped_column(Date, nullable=False)
    level: Mapped[str | None] = mapped_column(String(16))
    median_pct: Mapped[float | None] = mapped_column(Float)
    mean_pct: Mapped[float | None] = mapped_column(Float)
    advance_ratio: Mapped[float | None] = mapped_column(Float)
    decline_ratio: Mapped[float | None] = mapped_column(Float)
    sample_n: Mapped[int] = mapped_column(Integer, default=0)
    valid_n: Mapped[int] = mapped_column(Integer, default=0)
    advance_n: Mapped[int] = mapped_column(Integer, default=0)
    decline_n: Mapped[int] = mapped_column(Integer, default=0)
    extreme_n: Mapped[int] = mapped_column(Integer, default=0)
    data_status: Mapped[str] = mapped_column(String(32), nullable=False)
    # available | partial | unavailable
    constituents_json: Mapped[str] = mapped_column(Text, default="[]")
    thresholds_json: Mapped[str] = mapped_column(Text, default="{}")
    method: Mapped[str] = mapped_column(String(64), default="median_heuristic")
    source: Mapped[str] = mapped_column(String(64), default="daily_metrics")
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class RawDocumentRow(Base):
    __tablename__ = "raw_documents"
    __table_args__ = (
        UniqueConstraint("content_hash", name="uq_raw_content_hash"),
        UniqueConstraint("url_hash", name="uq_raw_url_hash"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text)
    content: Mapped[str | None] = mapped_column(Text)  # extracted body
    url: Mapped[str] = mapped_column(String(1024), nullable=False)
    publisher: Mapped[str] = mapped_column(String(256), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    language: Mapped[str | None] = mapped_column(String(16))
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_name: Mapped[str | None] = mapped_column(String(256))
    source_tier: Mapped[str] = mapped_column(String(8), default="C")
    source_category: Mapped[str] = mapped_column(String(64), default="professional_media")
    document_type: Mapped[str] = mapped_column(String(32), default="news")
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    url_hash: Mapped[str | None] = mapped_column(String(64))
    body_hash: Mapped[str | None] = mapped_column(String(64))
    reprint_of_hash: Mapped[str | None] = mapped_column(String(64))
    raw_metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)


class DocumentLinkRow(Base):
    """Source relationships (e.g. reprint → canonical) for Phase 2 dedupe graph."""

    __tablename__ = "document_links"
    __table_args__ = (
        UniqueConstraint(
            "from_content_hash", "to_content_hash", "relation", name="uq_document_link"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    from_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    to_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    relation: Mapped[str] = mapped_column(String(32), nullable=False)
    # reprint_of | same_url | same_body
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ReportRunRow(Base):
    __tablename__ = "report_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    report_type: Mapped[str] = mapped_column(String(32), nullable=False)
    report_key: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="draft")
    summary: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    error_summary: Mapped[str | None] = mapped_column(Text)


class SourceHealthRow(Base):
    """Latest collect health per source_id (overwrite on each run)."""

    __tablename__ = "source_health"
    __table_args__ = (UniqueConstraint("source_id", name="uq_source_health"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, default=0)
    http_status: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    latest_published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class JevResultRow(Base):
    """Jev call log (architecture master §10.6)."""

    __tablename__ = "jev_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[str | None] = mapped_column(String(64))
    event_id: Mapped[str | None] = mapped_column(String(64))
    task_id: Mapped[str] = mapped_column(String(64), nullable=False)
    task_version: Mapped[str] = mapped_column(String(32), nullable=False)
    model_name: Mapped[str | None] = mapped_column(String(128))
    model_version: Mapped[str | None] = mapped_column(String(128))
    input_hash: Mapped[str | None] = mapped_column(String(64))
    input_id: Mapped[str | None] = mapped_column(String(128))
    result_json: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float)
    validation_status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class JevReviewQueueRow(Base):
    """Minimal human review queue for UNKNOWN / high-risk Jev outputs."""

    __tablename__ = "jev_review_queue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(String(64), nullable=False)
    input_id: Mapped[str] = mapped_column(String(128), nullable=False)
    validation_status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="pending")
    # pending | reviewed | dismissed
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EventEvidenceRow(Base):
    """Event ↔ document evidence links (architecture master §10.5)."""

    __tablename__ = "event_evidence"
    __table_args__ = (
        UniqueConstraint("event_id", "document_id", "evidence_role", name="uq_event_evidence"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    document_id: Mapped[str] = mapped_column(String(64), nullable=False)
    # stores RawDocumentRow.content_hash (stable doc id)
    evidence_role: Mapped[str] = mapped_column(String(32), default="supporting")
    # primary | supporting | reprint | conflicting
    evidence_grade: Mapped[str | None] = mapped_column(String(8))
    evidence_excerpt: Mapped[str | None] = mapped_column(Text)
    source_relationship: Mapped[str | None] = mapped_column(String(32))
    # original | reprint | same_body | related
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class GptAnalysisRow(Base):
    """GPT deep-analysis records (architecture master §10.7). Never mutates market raw data."""

    __tablename__ = "gpt_analyses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    analysis_type: Mapped[str] = mapped_column(String(64), nullable=False)
    # deep_research | chain_impact | expectation_gap | risk_explain
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str | None] = mapped_column(String(128))
    analysis_json: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_refs: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="ok")
    # ok | skipped | not_configured | error


class ResearchThesisRow(Base):
    """Research thesis registry (architecture master §9 / §10.12)."""

    __tablename__ = "research_theses"
    __table_args__ = (UniqueConstraint("thesis_id", name="uq_thesis_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    thesis_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    # Lifecycle: ACTIVE | UNDER_REVIEW | REJECTED | CONFIRMED
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE")
    # Last weekly review: CONFIRMED | WEAKENED | INVALIDATED | UNCHANGED | NEEDS_REVIEW
    last_review_status: Mapped[str | None] = mapped_column(String(32))
    confidence: Mapped[float | None] = mapped_column(Float)
    supporting_events_json: Mapped[str] = mapped_column(Text, default="[]")
    opposing_events_json: Mapped[str] = mapped_column(Text, default="[]")
    owner_notes: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(64), default="user_supplied_framework")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ThesisReviewRow(Base):
    """Weekly thesis review history (append-only)."""

    __tablename__ = "thesis_reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    thesis_id: Mapped[str] = mapped_column(String(64), nullable=False)
    week_id: Mapped[str] = mapped_column(String(16), nullable=False)
    review_status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    event_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class IndustryHardObservationRow(Base):
    """Structured industry hard-data rows (architecture master §6.3).

    Prices, tender amounts, utilization — never invent values. Use data_status
    NOT_AVAILABLE when no public source yields a verifiable number.
    """

    __tablename__ = "industry_hard_observations"
    __table_args__ = (
        UniqueConstraint(
            "field_id",
            "observation_date",
            "source_id",
            "record_key",
            name="uq_industry_hard",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    field_id: Mapped[str] = mapped_column(String(64), nullable=False)
    # optical_800g_quote | hbm3e_spot_price | domestic_equipment_tender_amount |
    # packaging_utilization | …
    observation_date: Mapped[date] = mapped_column(Date, nullable=False)
    product_spec: Mapped[str | None] = mapped_column(String(256))
    value: Mapped[float | None] = mapped_column(Float)
    currency: Mapped[str | None] = mapped_column(String(16))
    unit: Mapped[str | None] = mapped_column(String(64))
    amount_type: Mapped[str | None] = mapped_column(String(32))
    # award | budget | contract | quote | utilization | status_only
    data_status: Mapped[str] = mapped_column(String(32), nullable=False)
    # available | partial | NOT_AVAILABLE | MISSING
    quote_quality: Mapped[str | None] = mapped_column(String(32))
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(1024))
    source_name: Mapped[str | None] = mapped_column(String(256))
    record_key: Mapped[str] = mapped_column(String(128), nullable=False)
    evidence_grade: Mapped[str | None] = mapped_column(String(8))
    title: Mapped[str | None] = mapped_column(String(512))
    notes: Mapped[str | None] = mapped_column(Text)
    metadata_json: Mapped[str] = mapped_column(Text, default="{}")
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)


class IndexDefinitionRow(Base):
    """Custom index methodology registry (architecture master §10.9)."""

    __tablename__ = "index_definitions"
    __table_args__ = (UniqueConstraint("index_id", name="uq_index_definition"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    index_id: Mapped[str] = mapped_column(String(64), nullable=False)
    index_name: Mapped[str] = mapped_column(String(256), nullable=False)
    methodology: Mapped[str] = mapped_column(String(128), nullable=False)
    # equal_weight_mean_close | equal_weight_returns | …
    constituents_json: Mapped[str] = mapped_column(Text, default="[]")
    weights_json: Mapped[str] = mapped_column(Text, default='"equal"')
    base_value: Mapped[float | None] = mapped_column(Float)
    effective_date: Mapped[date | None] = mapped_column(Date)
    methodology_version: Mapped[str] = mapped_column(String(32), nullable=False)
    market: Mapped[str | None] = mapped_column(String(8))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    notes: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CalculatedMetricRow(Base):
    """Persisted derived metric values (architecture master §10.10)."""

    __tablename__ = "calculated_metrics"
    __table_args__ = (
        UniqueConstraint(
            "metric_name",
            "metric_date",
            "calculation_method",
            name="uq_calculated_metric",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    metric_name: Mapped[str] = mapped_column(String(128), nullable=False)
    metric_date: Mapped[date] = mapped_column(Date, nullable=False)
    metric_value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(64))
    calculation_method: Mapped[str] = mapped_column(String(128), nullable=False)
    methodology_version: Mapped[str] = mapped_column(String(32), nullable=False)
    input_refs_json: Mapped[str] = mapped_column(Text, default="[]")
    data_status: Mapped[str] = mapped_column(String(32), nullable=False)
    # available | partial | unavailable | NOT_AVAILABLE
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class OpticalPriceObservationRow(Base):
    """Explicit optical module quote points from public text (never invented)."""

    __tablename__ = "optical_price_observations"
    __table_args__ = (
        UniqueConstraint(
            "product_spec",
            "channel",
            "volume_bucket",
            "quote_date",
            "source_id",
            "document_id",
            name="uq_optical_price",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    metric_id: Mapped[str] = mapped_column(String(64), nullable=False)
    product_spec: Mapped[str] = mapped_column(String(128), nullable=False)
    channel: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    volume_bucket: Mapped[str] = mapped_column(String(64), nullable=False, default="unknown")
    price: Mapped[float] = mapped_column(Float, nullable=False)
    currency: Mapped[str] = mapped_column(String(16), nullable=False, default="USD")
    unit: Mapped[str] = mapped_column(String(64), nullable=False, default="USD/module")
    quote_date: Mapped[date] = mapped_column(Date, nullable=False)
    quote_type: Mapped[str | None] = mapped_column(String(64))
    # spot | contract | asp_press | unknown — aligned with channel when set
    quantity: Mapped[float | None] = mapped_column(Float)
    region: Mapped[str | None] = mapped_column(String(64))
    # unknown unless disclosed
    trade_terms: Mapped[str | None] = mapped_column(String(64))
    # FOB | CIF | DDP | unknown — different terms never compared
    previous_price: Mapped[float | None] = mapped_column(Float)
    price_change: Mapped[float | None] = mapped_column(Float)
    price_change_pct: Mapped[float | None] = mapped_column(Float)
    quote_quality: Mapped[str | None] = mapped_column(String(64))
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    document_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    source_url: Mapped[str | None] = mapped_column(String(1024))
    methodology_version: Mapped[str] = mapped_column(String(32), nullable=False)
    data_status: Mapped[str] = mapped_column(String(32), nullable=False, default="available")
    notes: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)


class CapexObservationRow(Base):
    """Cloud-vendor CapEx actuals / guidance extracted from SEC/IR documents."""

    __tablename__ = "capex_observations"
    __table_args__ = (
        UniqueConstraint(
            "ticker",
            "period",
            "metric_kind",
            "source_id",
            "document_id",
            name="uq_capex_obs",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    metric_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ticker: Mapped[str] = mapped_column(String(16), nullable=False)
    company: Mapped[str | None] = mapped_column(String(128))
    period: Mapped[str] = mapped_column(String(32), nullable=False)
    # e.g. 2025Q1 | FY2025 | guidance_2025
    metric_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # total_capex | ai_capex | guidance_total | guidance_ai
    value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str] = mapped_column(String(64), nullable=False, default="USD_billions")
    currency: Mapped[str] = mapped_column(String(16), nullable=False, default="USD")
    yoy_change: Mapped[float | None] = mapped_column(Float)
    qoq_change: Mapped[float | None] = mapped_column(Float)
    management_guidance: Mapped[str | None] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source_ids_json: Mapped[str] = mapped_column(Text, default="[]")
    document_id: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    source_url: Mapped[str | None] = mapped_column(String(1024))
    evidence_grade: Mapped[str | None] = mapped_column(String(8))
    methodology_version: Mapped[str] = mapped_column(String(32), nullable=False)
    data_status: Mapped[str] = mapped_column(String(32), nullable=False)
    excerpt: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_mock: Mapped[bool] = mapped_column(Boolean, default=False)
    # Round-2 quality fields
    period_type: Mapped[str | None] = mapped_column(String(16))
    # quarter | annual | unknown
    fiscal_period: Mapped[str | None] = mapped_column(String(32))
    capex_definition: Mapped[str | None] = mapped_column(String(128))
    reported_value: Mapped[float | None] = mapped_column(Float)
    reported_unit: Mapped[str | None] = mapped_column(String(32))
    source_document_id: Mapped[str | None] = mapped_column(String(64))
    source_excerpt: Mapped[str | None] = mapped_column(Text)
    extraction_method: Mapped[str | None] = mapped_column(String(64))
    change_status: Mapped[str | None] = mapped_column(String(32))
    # CHANGED | UNCHANGED | UNDETERMINED | INVALID_COMPARISON
    includes_finance_leases: Mapped[str | None] = mapped_column(String(16))
    # yes | no | unknown
    # Round-4 semantic governance
    account_label_raw: Mapped[str | None] = mapped_column(String(256))
    # Original line-item / phrase from source text
    account_type: Mapped[str | None] = mapped_column(String(32))
    # CASH_CAPEX | LEASE_ADDITIONS | PPE_ACCOUNTS_PAYABLE | DEPRECIATION_EXPENSE |
    # CAPEX_GUIDANCE | AI_SPECIFIC_CAPEX | OTHER | UNKNOWN
    verification_status: Mapped[str | None] = mapped_column(String(32))
    # VERIFIED | UNVERIFIED | INVALID | UNKNOWN
    evidence_status: Mapped[str | None] = mapped_column(String(32))
    # AVAILABLE | NOT_FOUND | UNKNOWN | CONFLICTED
    guidance_as_of: Mapped[date | None] = mapped_column(Date)
    # Document publish/fetch date for CAPEX_GUIDANCE revision history


class CollectionQualityRunRow(Base):
    """Per-pipeline collection/quality snapshot for daily optical metrics."""

    __tablename__ = "collection_quality_runs"
    __table_args__ = (
        UniqueConstraint("pipeline", "as_of_date", "run_id", name="uq_collection_quality"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    pipeline: Mapped[str] = mapped_column(String(64), nullable=False)
    as_of_date: Mapped[str] = mapped_column(String(16), nullable=False)
    run_id: Mapped[str] = mapped_column(String(128), nullable=False)
    report_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    data_status: Mapped[str] = mapped_column(String(32), nullable=False)
    collection_status: Mapped[str] = mapped_column(String(32), nullable=False)
    missing_reason: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
