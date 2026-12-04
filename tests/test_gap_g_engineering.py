"""Gap G: data dictionary / schedule docs + index_definitions / calculated_metrics tables."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import select

from indusradar.db.models import CalculatedMetricRow, IndexDefinitionRow, MarketObservationRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.index_registry import (
    load_index_definitions,
    persist_market_core_calculated_metrics,
    sync_index_definitions,
    upsert_calculated_metric,
)
from indusradar.market_core import compute_market_core_derived
from indusradar.schedule_jobs import CRON_HINT
from indusradar.settings import REPO_ROOT, Settings

ROOT = Path(__file__).resolve().parents[1]


def _settings(tmp_path, **kwargs) -> Settings:
    base = dict(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'gapg.db'}",
        watchlist_path=str(ROOT / "config" / "watchlist.yaml"),
        index_definitions_path=str(ROOT / "config" / "index_definitions.yaml"),
        jev_api_key="",
        llm_api_key="",
    )
    base.update(kwargs)
    return Settings(**base)


def test_index_definitions_yaml_loads():
    file = load_index_definitions(ROOT / "config" / "index_definitions.yaml")
    ids = {i.index_id for i in file.indices}
    assert "cn_optical_module" in ids
    assert "us_ai_compute" in ids
    optical = next(i for i in file.indices if i.index_id == "cn_optical_module")
    assert optical.methodology == "equal_weight_mean_close"
    assert len(optical.constituents) == 3


def test_sync_index_definitions_idempotent(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    with get_session(settings) as session:
        r1 = sync_index_definitions(session, settings=settings)
        assert r1["total"] == 2
        assert r1["created"] == 2
        r2 = sync_index_definitions(session, settings=settings)
        assert r2["created"] == 0
        assert r2["updated"] == 2
        rows = list(session.scalars(select(IndexDefinitionRow)).all())
        assert len(rows) == 2
        by_id = {r.index_id: r for r in rows}
        assert by_id["us_ai_compute"].base_value == 100.0
        assert "NVDA" in by_id["us_ai_compute"].constituents_json


def test_calculated_metrics_upsert_and_persist(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 3)
    now = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
    with get_session(settings) as session:
        session.add(
            MarketObservationRow(
                symbol="us_ai_compute",
                display_name="AI算力自建等权指数",
                market="US",
                trade_date=day,
                timezone="America/New_York",
                close=101.5,
                previous_close=100.0,
                return_1d=0.015,
                pct_change=1.5,
                currency="USD",
                provider="index_equal_weight_returns",
                source_id="index_equal_weight_returns",
                fetched_at=now,
                is_mock=False,
                data_status="available",
                methodology_version="1.0",
            )
        )
        session.flush()
        n = persist_market_core_calculated_metrics(session, day)
        assert n >= 3
        ai = session.scalar(
            select(CalculatedMetricRow).where(
                CalculatedMetricRow.metric_name == "index_level:us_ai_compute",
                CalculatedMetricRow.metric_date == day,
            )
        )
        assert ai is not None
        assert ai.metric_value == 101.5
        assert ai.data_status == "available"
        optical = session.scalar(
            select(CalculatedMetricRow).where(
                CalculatedMetricRow.metric_name == "index_level:cn_optical_module",
                CalculatedMetricRow.metric_date == day,
            )
        )
        assert optical is not None
        assert optical.metric_value is None
        assert optical.data_status == "unavailable"

        upsert_calculated_metric(
            session,
            metric_name="index_level:us_ai_compute",
            metric_date=day,
            metric_value=102.0,
            unit="index_level",
            calculation_method="index_equal_weight_returns",
            methodology_version="1.0",
            input_refs=["retry"],
            data_status="available",
        )
        rows = list(
            session.scalars(
                select(CalculatedMetricRow).where(
                    CalculatedMetricRow.metric_name == "index_level:us_ai_compute",
                    CalculatedMetricRow.metric_date == day,
                )
            ).all()
        )
        assert len(rows) == 1
        assert rows[0].metric_value == 102.0


def test_market_core_syncs_index_defs(tmp_path):
    settings = _settings(tmp_path)
    reset_engine_cache()
    init_db(settings)
    day = date(2026, 12, 3)
    with get_session(settings) as session:
        result = compute_market_core_derived(session, day, settings=settings)
        assert result["index_definitions_synced"] == 2
        assert result["calculated_metrics_written"] >= 3
        assert session.scalar(select(IndexDefinitionRow).limit(1)) is not None


def test_cron_hint_documents_calendar_and_no_launchagents():
    assert "LaunchAgents" in CRON_HINT
    assert "Asia/Shanghai" in CRON_HINT
    assert "America/New_York" in CRON_HINT
    assert "run-daily" in CRON_HINT
    assert "run-weekly" in CRON_HINT
    assert (REPO_ROOT / "docs" / "SCHEDULE.md").is_file()
    assert (REPO_ROOT / "docs" / "DATA_DICTIONARY.md").is_file()
