"""Dependency-free classification metrics used by both model tasks."""

from __future__ import annotations

from collections import Counter
from typing import Sequence


def _safe_div(numerator: float, denominator: float) -> float:
    return float(numerator) / float(denominator) if denominator else 0.0


def confusion_matrix(
    y_true: Sequence[int],
    y_pred: Sequence[int],
    labels: Sequence[int],
) -> list[list[int]]:
    positions = {label: index for index, label in enumerate(labels)}
    matrix = [[0 for _ in labels] for _ in labels]
    for truth, prediction in zip(y_true, y_pred, strict=False):
        matrix[positions[truth]][positions[prediction]] += 1
    return matrix


def classification_metrics(
    y_true: Sequence[int],
    y_pred: Sequence[int],
    label_names: Sequence[str],
) -> dict[str, object]:
    if len(y_true) != len(y_pred):
        raise ValueError("y_true/y_pred length mismatch")
    if not y_true:
        raise ValueError("cannot evaluate an empty dataset")
    label_ids = list(range(len(label_names)))
    matrix = confusion_matrix(y_true, y_pred, label_ids)

    per_class: dict[str, dict[str, float | int]] = {}
    supports: list[int] = []
    precisions: list[float] = []
    recalls: list[float] = []
    f1_scores: list[float] = []
    for index, name in enumerate(label_names):
        true_positive = matrix[index][index]
        support = sum(matrix[index])
        predicted = sum(matrix[row][index] for row in range(len(label_names)))
        precision = _safe_div(true_positive, predicted)
        recall = _safe_div(true_positive, support)
        f1 = _safe_div(2 * precision * recall, precision + recall)
        per_class[name] = {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "support": support,
        }
        supports.append(support)
        precisions.append(precision)
        recalls.append(recall)
        f1_scores.append(f1)

    total_support = sum(supports)
    accuracy = _safe_div(
        sum(matrix[index][index] for index in range(len(label_names))),
        total_support,
    )
    macro_precision = _safe_div(sum(precisions), len(precisions))
    macro_recall = _safe_div(sum(recalls), len(recalls))
    macro_f1 = _safe_div(sum(f1_scores), len(f1_scores))
    weighted_precision = _safe_div(
        sum(precision * support for precision, support in zip(precisions, supports, strict=False)),
        total_support,
    )
    weighted_recall = _safe_div(
        sum(recall * support for recall, support in zip(recalls, supports, strict=False)),
        total_support,
    )
    weighted_f1 = _safe_div(
        sum(f1 * support for f1, support in zip(f1_scores, supports, strict=False)),
        total_support,
    )
    label_counts = Counter(
        label_names[index] for index in y_true
    )

    return {
        "sample_count": len(y_true),
        "accuracy": accuracy,
        "precision_macro": macro_precision,
        "recall_macro": macro_recall,
        "f1_macro": macro_f1,
        "precision_weighted": weighted_precision,
        "recall_weighted": weighted_recall,
        "f1_weighted": weighted_f1,
        "per_class": per_class,
        "confusion_matrix": matrix,
        "labels": list(label_names),
        "support_by_label": dict(sorted(label_counts.items())),
    }


__all__ = ["classification_metrics", "confusion_matrix"]
