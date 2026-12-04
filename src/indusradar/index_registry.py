"""Index definitions + calculated metrics (architecture master §10.9 / §10.10)."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from indusradar.db.models import (
    BoardSentimentRow,
    CalculatedMetricRow,
    IndexDefinitionRow,
    MarketObservationRow,
)
from indusradar.market_quality import INDEX_METHODOLOGY_VERSION
from indusradar.settings import REPO_ROOT, Settings, get_settings

DEFAULT_INDEX_DEFINITIONS_PATH = REPO_ROOT / "config" / "index_definitions.yaml"


class IndexDefinitionConfig(BaseModel):
    index_id: str
    index_name: str
    methodology: str
    constituents: list[str] = Field(default_factory=list)
    weights: Any = "equal"
    base_value: float | None = None
    effective_date: date | None = None
    market: str | None = None
    enabled: bool = True
    notes: str | None = None


class IndexDefinitionsFile(BaseModel):
    methodology_version: str = INDEX_METHODOLOGY_VERSION
    indices: list[IndexDefinitionConfig] = Field(default_factory=list)


def load_index_definitions(path: Path | str | None = None) -> IndexDefinitionsFile:
    p = Path(path) if path else DEFAULT_INDEX_DEFINITIONS_PATH
    if not p.exists():
        raise FileNotFoundError(f"Index definitions not found: {p}")
    with p.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return IndexDefinitionsFile.model_validate(data)


def sync_index_definitions(
    session: Session,
    *,
    path: Path | str | None = None,
    settings: Settings | None = None,
) -> dict[str, int]:
    """Upsert YAML index definitions into ``index_definitions`` (idempotent)."""
    settings = settings or get_settings()
    cfg_path = path or getattr(settings, "index_definitions_path", None) or DEFAULT_INDEX_DEFINITIONS_PATH
    file = load_index_definitions(cfg_path)
    now = datetime.now(timezone.utc)
    created = updated = 0
    for item in file.indices:
        existing = session.scalar(
            select(IndexDefinitionRow).where(IndexDefinitionRow.index_id == item.index_id)
        )
        payload = {
            "index_name": item.index_name,
            "methodology": item.methodology,
            "constituents_json": json.dumps(item.constituents, ensure_ascii=False),
            "weights_json": json.dumps(item.weights, ensure_ascii=False),
            "base_value": item.base_value,
            "effective_date": item.effective_date,
            "methodology_version": file.methodology_version,
            "market": item.market,
            "enabled": item.enabled,
            "notes": item.notes,
            "updated_at": now,
        }
        if existing:
            for k, v in payload.items():
                setattr(existing, k, v)
            updated += 1
        else:
            session.add(IndexDefinitionRow(index_id=item.index_id, **payload))
            created += 1
    session.flush()
    return {"created": created, "updated": updated, "total": created + updated}


def upsert_calculated_metric(
    session: Session,
    *,
    metric_name: str,
    metric_date: date,
    metric_value: float | None,
    unit: str | None,
    calculation_method: str,
    methodology_version: str,
    input_refs: list[str],
    data_status: str,
) -> CalculatedMetricRow:
    """Idempotent write to ``calculated_metrics`` on (name, date, method)."""
    existing = session.scalar(
        select(CalculatedMetricRow).where(
            CalculatedMetricRow.metric_name == metric_name,
            CalculatedMetricRow.metric_date == metric_date,
            CalculatedMetricRow.calculation_method == calculation_method,
        )
    )
    now = datetime.now(timezone.utc)
    payload = {
        "metric_value": metric_value,
        "unit": unit,
        "methodology_version": methodology_version,
        "input_refs_json": json.dumps(input_refs, ensure_ascii=False),
        "data_status": data_status,
        "computed_at": now,
    }
    if existing:
        for k, v in payload.items():
            setattr(existing, k, v)
        session.flush()
        return existing
    row = CalculatedMetricRow(
        metric_name=metric_name,
        metric_date=metric_date,
        calculation_method=calculation_method,
        **payload,
    )
    session.add(row)
    session.flush()
    return row


def persist_market_core_calculated_metrics(
    session: Session,
    trade_date: date,
    *,
    methodology_version: str = INDEX_METHODOLOGY_VERSION,
) -> int:
    """Mirror key market-core derived levels into ``calculated_metrics``.

    Writes only when a real observation / sentiment row exists — never invents.
    """
    written = 0
    specs: list[tuple[str, str, str, str]] = [
        # metric_name, symbol, market, provider
        ("index_level:us_ai_compute", "us_ai_compute", "US", "index_equal_weight_returns"),
        ("index_level:cn_optical_module", "cn_optical_module", "CN", "basket_equal_weight"),
    ]
    for metric_name, symbol, market, provider in specs:
        row = session.scalar(
            select(MarketObservationRow)
            .where(
                MarketObservationRow.symbol == symbol,
                MarketObservationRow.market == market,
                MarketObservationRow.provider == provider,
                MarketObservationRow.trade_date == trade_date,
                MarketObservationRow.is_mock.is_(False),
            )
            .order_by(MarketObservationRow.id.desc())
        )
        if row is None or row.close is None:
            upsert_calculated_metric(
                session,
                metric_name=metric_name,
                metric_date=trade_date,
                metric_value=None,
                unit="index_level",
                calculation_method=provider,
                methodology_version=methodology_version,
                input_refs=[f"market_observations:{symbol}:{trade_date.isoformat()}"],
                data_status="unavailable",
            )
            written += 1
            continue
        upsert_calculated_metric(
            session,
            metric_name=metric_name,
            metric_date=trade_date,
            metric_value=float(row.close),
            unit="index_level",
            calculation_method=provider,
            methodology_version=row.methodology_version or methodology_version,
            input_refs=[
                f"market_observations:{symbol}:{trade_date.isoformat()}",
                f"provider:{provider}",
            ],
            data_status=row.data_status or "available",
        )
        written += 1

    sent = session.scalar(
        select(BoardSentimentRow).where(
            BoardSentimentRow.board_id == "ai_compute_sample",
            BoardSentimentRow.trade_date == trade_date,
        )
    )
    if sent is None:
        upsert_calculated_metric(
            session,
            metric_name="board_sentiment_median:ai_compute_sample",
            metric_date=trade_date,
            metric_value=None,
            unit="pct",
            calculation_method="median_heuristic",
            methodology_version=methodology_version,
            input_refs=[f"board_sentiment:ai_compute_sample:{trade_date.isoformat()}"],
            data_status="unavailable",
        )
        written += 1
    else:
        upsert_calculated_metric(
            session,
            metric_name="board_sentiment_median:ai_compute_sample",
            metric_date=trade_date,
            metric_value=sent.median_pct,
            unit="pct",
            calculation_method=sent.method or "median_heuristic",
            methodology_version=methodology_version,
            input_refs=[
                f"board_sentiment:ai_compute_sample:{trade_date.isoformat()}",
                f"valid_n:{sent.valid_n}",
            ],
            data_status=sent.data_status,
        )
        written += 1
    return written
