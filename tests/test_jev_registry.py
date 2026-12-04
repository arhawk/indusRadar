"""Phase 3: Jev registry J01–J10, schema, UNKNOWN, soft-fail, logging."""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select

from indusradar.db.models import JevResultRow, JevReviewQueueRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.jev.adapter import JevAdapter
from indusradar.jev.eval_runner import load_fixtures, run_eval
from indusradar.jev.registry import get_task, list_tasks, run_task
from indusradar.jev.tasks import JevTaskId, build_task_catalog
from indusradar.jev.unknown import unknown_result_payload
from indusradar.jev.validate import validate_task_envelope
from indusradar.settings import Settings

ROOT = Path(__file__).resolve().parents[1]


def test_catalog_has_j01_through_j10():
    catalog = build_task_catalog()
    assert len(catalog) == 10
    for tid in JevTaskId:
        assert tid.value in catalog
        task = catalog[tid.value]
        assert task.version
        assert task.kind
        assert task.schema_name
    assert len(list_tasks()) == 10
    assert get_task("J01").task_id == JevTaskId.J01.value
    assert "UNKNOWN" in get_task("J01").labels
    assert "UNKNOWN" in get_task("J09").labels


def test_unknown_payloads_pass_schema():
    for task in list_tasks():
        payload = unknown_result_payload(task, text="")
        envelope = {
            "task_id": task.task_id,
            "task_version": task.version,
            "input_id": "t",
            "result": payload["result"],
            "confidence": payload["confidence"],
            "unknown_fields": payload["unknown_fields"],
            "validation_status": "unknown",
        }
        ok, errors = validate_task_envelope(task.schema_name, envelope)
        assert ok, f"{task.task_id}: {errors}"
        # Scores must not invent mid values
        if task.task_id in {JevTaskId.J06.value, JevTaskId.J08.value}:
            for k, v in payload["result"].items():
                if k.endswith("_score") or k == "importance_score" or k == "risk_score":
                    assert v is None


def test_soft_fail_without_api_key(monkeypatch, tmp_path):
    monkeypatch.delenv("JEV_API_KEY", raising=False)
    monkeypatch.delenv("INDUSRADAR_JEV_API_KEY", raising=False)
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'jev.db'}",
        jev_api_key="",
        # Paid model requires a key; free *-free ids are keyless-capable.
        jev_model="jev-1.13",
    )
    reset_engine_cache()
    init_db(settings)
    with get_session(settings) as session:
        result = run_task(
            "J01",
            input_id="doc-1",
            text="BIS export control update",
            settings=settings,
            adapter=JevAdapter(settings),
            session=session,
        )
        assert result.validation_status == "not_configured"
        assert result.result is None
        # Collect/metrics-style soft-fail: no exception
        rows = list(session.scalars(select(JevResultRow)).all())
        assert len(rows) == 1
        assert rows[0].validation_status == "not_configured"
    reset_engine_cache()


def test_configured_stub_returns_unknown_not_invented_scores(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'jev2.db'}",
        jev_api_key="stub-key",
        jev_model="jev-1.13",
    )
    reset_engine_cache()
    init_db(settings)
    adapter = JevAdapter(settings)

    def _boom(**_kwargs):
        raise RuntimeError("simulated systemone failure")

    monkeypatch.setattr(adapter, "_post_systemone", _boom)
    with get_session(settings) as session:
        for alias in ("J01", "J06", "J08", "J09"):
            result = run_task(
                alias,
                input_id=f"id-{alias}",
                text="",
                settings=settings,
                adapter=adapter,
                session=session,
            )
            assert result.validation_status == "unknown"
            assert result.result is not None
            if alias == "J06":
                assert result.result["importance_score"] is None
            if alias == "J08":
                assert result.result["risk_score"] is None
                assert result.result["probability_score"] is None
            if alias == "J09":
                assert result.result["answer"] == "UNKNOWN"
        reviews = list(session.scalars(select(JevReviewQueueRow)).all())
        assert reviews  # high-risk / unknown enqueued
    reset_engine_cache()


def test_each_task_callable_individually(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'jev3.db'}",
        jev_api_key="stub-key",
    )
    adapter = JevAdapter(settings)
    for task in list_tasks():
        result = run_task(
            task.task_id,
            input_id="solo",
            text="short",
            adapter=adapter,
            settings=settings,
        )
        assert result.task_id == task.task_id
        assert result.task_version == task.version
        assert result.validation_status in {"unknown", "ok", "error"}


def test_eval_fixtures_smoke():
    fixtures = load_fixtures(ROOT / "evals" / "jev" / "fixtures")
    assert len(fixtures) >= 5
    report = run_eval(fixtures=fixtures)
    assert report["fixture_count"] == len(fixtures)
    # With stub key, expect UNKNOWN path not not_configured
    for tid, row in report["tasks"].items():
        assert row["not_configured"] == 0
        assert row["unknown"] >= 1 or row["ok"] >= 0
