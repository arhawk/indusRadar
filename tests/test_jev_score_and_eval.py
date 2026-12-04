"""Gap B: J06/J08 Score criteria ≤10, score persistence, eval confusion matrix, review queue."""

from __future__ import annotations

from sqlalchemy import select

from indusradar.db.models import JevResultRow, JevReviewQueueRow
from indusradar.db.session import get_session, init_db, reset_engine_cache
from indusradar.jev.adapter import (
    SCORE_CRITERIA_MAX,
    JevAdapter,
    JevCallResult,
    JevTaskKind,
    build_score_criteria,
    map_level_score_to_scale,
)
from indusradar.jev.eval_runner import load_fixtures, run_eval
from indusradar.jev.metrics import confusion_matrix, macro_f1, per_label_scores
from indusradar.jev.registry import get_task, run_task
from indusradar.jev.review import list_pending_reviews, list_reviews, resolve_review
from indusradar.jev.tasks import J06_SCORE_LEVELS, J08_SCORE_LEVELS, JevTaskId
from indusradar.settings import Settings, REPO_ROOT


def test_score_criteria_respects_systemone_max():
    criteria = build_score_criteria(scale=(0.0, 10.0))
    assert SCORE_CRITERIA_MAX == 10
    assert 2 <= len(criteria) <= SCORE_CRITERIA_MAX
    assert len(criteria) == 10  # 0–10 business scale → 10 levels (0..9)
    assert len(J06_SCORE_LEVELS) <= SCORE_CRITERIA_MAX
    assert len(J08_SCORE_LEVELS) <= SCORE_CRITERIA_MAX
    assert len(get_task("J06").score_levels) == 10
    assert len(get_task("J08").score_levels) == 10


def test_map_level_score_clamps_to_scale():
    assert map_level_score_to_scale(0, scale=(0.0, 10.0), n_levels=10) == 0.0
    assert map_level_score_to_scale(9, scale=(0.0, 10.0), n_levels=10) == 10.0
    assert map_level_score_to_scale(4.5, scale=(0.0, 10.0), n_levels=10) == 5.0
    assert map_level_score_to_scale(99, scale=(0.0, 10.0), n_levels=10) == 10.0
    assert map_level_score_to_scale(-3, scale=(0.0, 10.0), n_levels=10) == 0.0


def test_j06_j08_scores_persist_when_valid(monkeypatch, tmp_path):
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'score.db'}",
        jev_api_key="test-key",
        jev_model="jev-1.13-free",
    )
    reset_engine_cache()
    init_db(settings)
    adapter = JevAdapter(settings)

    def _fake_score(**kwargs):
        # Simulate SystemOne: ≤10 criteria, fractional level score.
        levels = kwargs.get("levels") or build_score_criteria(scale=kwargs.get("scale"))
        assert len(levels) <= SCORE_CRITERIA_MAX
        raw = 7.2  # level index on 0..9
        mapped = map_level_score_to_scale(raw, scale=kwargs.get("scale") or (0.0, 10.0), n_levels=len(levels))
        return JevCallResult(
            task_id=kwargs["task_id"],
            task_kind=JevTaskKind.SCORE,
            task_version=kwargs.get("task_version", "1.0"),
            input_id=kwargs["input_id"],
            result={"score": mapped, "raw_level_score": raw, "n_levels": len(levels)},
            confidence=0.81,
            validation_status="ok",
        )

    monkeypatch.setattr(adapter, "score", _fake_score)
    with get_session(settings) as session:
        for alias, field in (("J06", "importance_score"), ("J08", "risk_score")):
            result = run_task(
                alias,
                input_id=f"doc-{alias}",
                text="台积电先进封装扩产，服务 AI 加速器客户。",
                adapter=adapter,
                settings=settings,
                session=session,
            )
            assert result.validation_status == "ok", result.error
            assert result.result is not None
            score = result.result[field]
            assert score is not None
            assert 0.0 <= float(score) <= 10.0
        rows = list(session.scalars(select(JevResultRow)).all())
        assert len(rows) == 2
        assert all(r.validation_status == "ok" for r in rows)
        assert all('"importance_score"' in r.result_json or '"risk_score"' in r.result_json for r in rows)
    reset_engine_cache()


def test_adapter_score_sends_at_most_10_criteria(monkeypatch, tmp_path):
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'crit.db'}",
        jev_api_key="test-key",
        jev_model="jev-1.13-free",
    )
    adapter = JevAdapter(settings)
    captured: dict = {}

    def _fake_post(*, state, question_id, question, timeout=60.0):
        captured["question"] = question
        return {
            "model": "jev-1.13-free",
            "answers": {
                question_id: {
                    "type": "score",
                    "score": 6.0,
                    "confidence": 0.7,
                    "legend": {},
                    "probabilities": {},
                }
            },
        }

    monkeypatch.setattr(adapter, "_post_systemone", _fake_post)
    result = adapter.score(
        task_id=JevTaskId.J06.value,
        input_id="x",
        text="capacity expansion",
        scale=(0.0, 10.0),
        levels=list(J06_SCORE_LEVELS),
    )
    assert result.ok
    assert len(captured["question"]["criteria"]) <= SCORE_CRITERIA_MAX
    assert 0.0 <= float(result.result["score"]) <= 10.0


def test_confusion_matrix_and_macro_f1():
    y_true = ["HBM", "HBM", "OPTICAL_MODULE", "UNKNOWN"]
    y_pred = ["HBM", "MEMORY", "OPTICAL_MODULE", "UNKNOWN"]
    cm = confusion_matrix(y_true, y_pred, labels=["HBM", "MEMORY", "OPTICAL_MODULE", "UNKNOWN"])
    assert cm["n"] == 4
    assert cm["pairs"]["HBM->HBM"] == 1
    assert cm["pairs"]["HBM->MEMORY"] == 1
    per = per_label_scores(y_true, y_pred)
    assert per["OPTICAL_MODULE"]["f1"] == 1.0
    assert macro_f1(per) is not None


def test_eval_fixtures_include_scores_and_confusion():
    fixtures = load_fixtures(REPO_ROOT / "evals" / "jev" / "fixtures")
    assert any(r["task_id"] in {"J06", "J06_IMPORTANCE_SCORE"} or r["task_id"] == "J06" for r in fixtures)
    assert any(r["task_id"] == "J08" for r in fixtures)
    assert any("stub_prediction" in r for r in fixtures)
    report = run_eval(fixtures=fixtures)
    assert report["fixture_count"] == len(fixtures)
    assert "J01" in report["confusion_matrices"] or "J01_TOPIC_CLASSIFICATION" in report["tasks"]
    # Stub key → smoke paths are unknown; confusion fixtures still produce matrices via stub_prediction.
    j01 = report["tasks"].get("J01")
    assert j01 is not None
    assert j01.get("confusion_matrix") is not None
    assert j01["confusion_matrix"]["n"] >= 1


def test_review_queue_list_and_resolve(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "indusradar.jev.adapter.read_jev_env",
        lambda *_a, **_k: {"JEV_API_KEY": "", "JEV_BASE_URL": "", "JEV_MODEL": ""},
    )
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite+pysqlite:///{tmp_path / 'rev.db'}",
        jev_api_key="stub-key",
        jev_model="jev-1.13",
    )
    reset_engine_cache()
    init_db(settings)
    adapter = JevAdapter(settings)
    monkeypatch.setattr(
        adapter,
        "_post_systemone",
        lambda **_k: (_ for _ in ()).throw(RuntimeError("offline review test")),
    )
    with get_session(settings) as session:
        run_task(
            "J06",
            input_id="rev-1",
            text="",
            settings=settings,
            adapter=adapter,
            session=session,
        )
        pending = list_pending_reviews(session)
        assert pending
        rid = pending[0].id
        resolved = resolve_review(session, rid, status="reviewed")
        assert resolved.status == "reviewed"
        assert resolved.reviewed_at is not None
        assert list_pending_reviews(session) == []
        assert list_reviews(session, status="reviewed")
        rows = list(session.scalars(select(JevReviewQueueRow)).all())
        assert rows[0].status == "reviewed"
    reset_engine_cache()
