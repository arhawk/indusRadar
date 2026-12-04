"""Minimal Jev fixture eval — accuracy / UNKNOWN / confusion matrix (offline fixtures)."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from indusradar.jev.adapter import JevAdapter
from indusradar.jev.metrics import (
    accuracy as metric_accuracy,
    confusion_matrix,
    macro_f1,
    per_label_scores,
)
from indusradar.jev.registry import run_task
from indusradar.settings import REPO_ROOT, Settings

DEFAULT_FIXTURES = REPO_ROOT / "evals" / "jev" / "fixtures"


def load_fixtures(path: Path | None = None) -> list[dict[str, Any]]:
    root = path or DEFAULT_FIXTURES
    rows: list[dict[str, Any]] = []
    if not root.exists():
        return rows
    for fp in sorted(root.glob("*.jsonl")):
        for line in fp.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            rows.append(json.loads(line))
    return rows


def _extract_got(result_obj: dict[str, Any] | None, field: str | None) -> Any:
    if not field or not isinstance(result_obj, dict):
        return None
    if field == "entities":
        return result_obj.get("entities")
    return result_obj.get(field)


def run_eval(
    *,
    fixtures: list[dict[str, Any]] | None = None,
    settings: Settings | None = None,
    adapter: JevAdapter | None = None,
) -> dict[str, Any]:
    """Evaluate fixtures. Soft-fail / UNKNOWN is counted, never invents gold labels.

    When fixtures provide ``expect.field`` + ``expect.label``, builds per-task
    confusion matrices and precision/recall/F1 (architecture §12.2).
    """
    # Offline default: configured adapter that never invents labels and never
    # touches the network. Missing-key / live scoring covered in unit tests.
    settings = settings or Settings(
        _env_file=None,
        jev_api_key="eval-stub-key-not-real",
        jev_model="jev-1.13",
    )
    if adapter is None:
        adapter = JevAdapter(settings)

        def _offline_post(**_kwargs: Any) -> dict[str, Any]:
            raise RuntimeError("offline jev-eval: network disabled")

        adapter._post_systemone = _offline_post  # type: ignore[method-assign]
    fixtures = fixtures if fixtures is not None else load_fixtures()
    by_task: dict[str, Counter[str]] = {}
    gold_by_task: dict[str, list[Any]] = defaultdict(list)
    pred_by_task: dict[str, list[Any]] = defaultdict(list)
    details: list[dict[str, Any]] = []
    for i, row in enumerate(fixtures):
        task_id = row["task_id"]
        text = row.get("text") or ""
        expect = row.get("expect") or {}
        result = run_task(
            task_id,
            input_id=row.get("input_id") or f"eval-{i}",
            text=text,
            adapter=adapter,
            settings=settings,
            extra=row.get("extra"),
        )
        c = by_task.setdefault(task_id, Counter())
        c["n"] += 1
        if result.validation_status == "not_configured":
            c["not_configured"] += 1
        elif result.validation_status == "unknown":
            c["unknown"] += 1
        elif result.validation_status == "ok":
            c["ok"] += 1
        else:
            c["error"] += 1

        label_field = expect.get("field")
        expect_label = expect.get("label")
        matched = None
        got: Any = None
        if label_field and expect_label is not None and isinstance(result.result, dict):
            got = _extract_got(result.result, label_field)
            # Optional offline stub: fixture supplies predicted label for matrix tests
            # without calling a live model (never invents gold; only the prediction side).
            if "stub_prediction" in row:
                got = row["stub_prediction"]
            matched = got == expect_label
            c["labeled"] += 1
            if matched:
                c["correct"] += 1
            if expect_label == "UNKNOWN" and got == "UNKNOWN":
                c["unknown_correct"] += 1
            gold_by_task[task_id].append(expect_label)
            pred_by_task[task_id].append(got)
        elif label_field == "entities" and isinstance(result.result, dict):
            # Empty entity list is the UNKNOWN-safe outcome for J10.
            got = result.result.get("entities")
            matched = got == []
            c["labeled"] += 1
            if matched:
                c["correct"] += 1
        elif expect.get("score_null") and label_field and isinstance(result.result, dict):
            got = result.result.get(label_field)
            matched = got is None
            c["labeled"] += 1
            if matched:
                c["correct"] += 1
        details.append(
            {
                "task_id": task_id,
                "input_id": result.input_id,
                "validation_status": result.validation_status,
                "matched": matched,
                "got": got if label_field else None,
                "expect": expect_label
                if expect_label is not None
                else ("null_score" if expect.get("score_null") else None),
            }
        )

    summary: dict[str, Any] = {}
    matrices: dict[str, Any] = {}
    for tid, c in by_task.items():
        n = c["n"] or 1
        labeled = c["labeled"] or 0
        gold = gold_by_task.get(tid) or []
        pred = pred_by_task.get(tid) or []
        per_label = per_label_scores(gold, pred) if gold else {}
        cm = confusion_matrix(gold, pred) if gold else None
        if cm is not None:
            matrices[tid] = cm
        summary[tid] = {
            "n": c["n"],
            "not_configured": c["not_configured"],
            "unknown": c["unknown"],
            "ok": c["ok"],
            "error": c["error"],
            "accuracy": (c["correct"] / labeled) if labeled else None,
            "labeled_accuracy": metric_accuracy(gold, pred) if gold else None,
            "unknown_rate": c["unknown"] / n,
            "precision_recall_f1": per_label,
            "macro_f1": macro_f1(per_label) if per_label else None,
            "confusion_matrix": cm,
        }
    return {
        "tasks": summary,
        "details": details,
        "fixture_count": len(fixtures),
        "confusion_matrices": matrices,
    }
