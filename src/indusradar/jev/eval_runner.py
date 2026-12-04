"""Minimal Jev fixture eval — accuracy / UNKNOWN rate (offline fixtures)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

from indusradar.jev.registry import get_task, run_task
from indusradar.jev.adapter import JevAdapter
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


def run_eval(
    *,
    fixtures: list[dict[str, Any]] | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Evaluate fixtures. Soft-fail / UNKNOWN is counted, never invents gold labels."""
    # Use a non-empty stub key so Choice/Score/Noul stubs fall through to UNKNOWN
    # payloads (schema-valid). Missing-key soft-fail is covered separately in unit tests.
    settings = settings or Settings(_env_file=None, jev_api_key="eval-stub-key-not-real")
    adapter = JevAdapter(settings)
    fixtures = fixtures if fixtures is not None else load_fixtures()
    by_task: dict[str, Counter[str]] = {}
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

        # Label match only when fixture provides expect.label and result has comparable field.
        label_field = expect.get("field")
        expect_label = expect.get("label")
        matched = None
        if label_field and expect_label is not None and isinstance(result.result, dict):
            got = result.result.get(label_field)
            matched = got == expect_label
            c["labeled"] += 1
            if matched:
                c["correct"] += 1
            if expect_label == "UNKNOWN" and got == "UNKNOWN":
                c["unknown_correct"] += 1
        elif label_field == "entities" and isinstance(result.result, dict):
            # Empty entity list is the UNKNOWN-safe outcome for J10.
            got = result.result.get("entities")
            matched = got == []
            c["labeled"] += 1
            if matched:
                c["correct"] += 1
        details.append(
            {
                "task_id": task_id,
                "input_id": result.input_id,
                "validation_status": result.validation_status,
                "matched": matched,
                "got": (result.result or {}).get(label_field) if label_field else None,
            }
        )

    summary = {}
    for tid, c in by_task.items():
        n = c["n"] or 1
        labeled = c["labeled"] or 0
        summary[tid] = {
            "n": c["n"],
            "not_configured": c["not_configured"],
            "unknown": c["unknown"],
            "ok": c["ok"],
            "error": c["error"],
            "accuracy": (c["correct"] / labeled) if labeled else None,
            "unknown_rate": c["unknown"] / n,
        }
    return {"tasks": summary, "details": details, "fixture_count": len(fixtures)}
