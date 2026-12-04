"""Offline classification metrics for Jev fixture eval (architecture §12.2)."""

from __future__ import annotations

from collections import Counter
from typing import Any, Hashable


def confusion_matrix(
    y_true: list[Hashable],
    y_pred: list[Hashable],
    *,
    labels: list[Hashable] | None = None,
) -> dict[str, Any]:
    """Build a confusion matrix (rows=true, cols=pred).

    Returns ``labels``, ``matrix`` (row-major counts), and ``pairs`` map
    ``f"{true}->{pred}" → count`` for compact serialization.
    """
    if len(y_true) != len(y_pred):
        raise ValueError("y_true and y_pred length mismatch")
    if labels is None:
        labels = sorted({*y_true, *y_pred}, key=lambda x: str(x))
    index = {lab: i for i, lab in enumerate(labels)}
    n = len(labels)
    matrix = [[0 for _ in range(n)] for _ in range(n)]
    pairs: Counter[str] = Counter()
    for t, p in zip(y_true, y_pred, strict=True):
        if t not in index or p not in index:
            continue
        matrix[index[t]][index[p]] += 1
        pairs[f"{t}->{p}"] += 1
    return {
        "labels": [str(x) for x in labels],
        "matrix": matrix,
        "pairs": dict(pairs),
        "n": len(y_true),
    }


def per_label_scores(
    y_true: list[Hashable],
    y_pred: list[Hashable],
    *,
    labels: list[Hashable] | None = None,
) -> dict[str, dict[str, float | None]]:
    """Precision / recall / F1 per label (absent label → None metrics)."""
    if labels is None:
        labels = sorted({*y_true, *y_pred}, key=lambda x: str(x))
    out: dict[str, dict[str, float | None]] = {}
    for lab in labels:
        tp = sum(1 for t, p in zip(y_true, y_pred, strict=True) if t == lab and p == lab)
        fp = sum(1 for t, p in zip(y_true, y_pred, strict=True) if t != lab and p == lab)
        fn = sum(1 for t, p in zip(y_true, y_pred, strict=True) if t == lab and p != lab)
        precision = (tp / (tp + fp)) if (tp + fp) else None
        recall = (tp / (tp + fn)) if (tp + fn) else None
        if precision is None or recall is None or (precision + recall) == 0:
            f1 = None if precision is None or recall is None else 0.0
        else:
            f1 = 2 * precision * recall / (precision + recall)
        out[str(lab)] = {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "support": float(tp + fn),
        }
    return out


def macro_f1(per_label: dict[str, dict[str, float | None]]) -> float | None:
    vals = [v["f1"] for v in per_label.values() if v.get("f1") is not None]
    if not vals:
        return None
    return sum(vals) / len(vals)


def accuracy(y_true: list[Hashable], y_pred: list[Hashable]) -> float | None:
    if not y_true:
        return None
    if len(y_true) != len(y_pred):
        raise ValueError("y_true and y_pred length mismatch")
    correct = sum(1 for t, p in zip(y_true, y_pred, strict=True) if t == p)
    return correct / len(y_true)
