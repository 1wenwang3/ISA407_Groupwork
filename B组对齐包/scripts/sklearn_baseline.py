"""B 线正式基线：sklearn TF-IDF + 逻辑回归，输出可写进报告的全部指标。

为什么单独一个脚本：
  项目自带的 app/ml 分类器是"零依赖纯 Python"实现，方便跑测试，但 SGD 不稳、
  验证集 F1 在 epoch 间大幅震荡。正式报数用 sklearn 的成熟实现更可靠，
  两者方法相同（字符 n-gram TF-IDF + 逻辑回归），只是求解器不同。

用法（backend 目录下）：
    PY="../../.venv-retrieval/bin/python"
    PYTHONPATH=. "$PY" scripts/sklearn_baseline.py
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import joblib
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    f1_score,
    precision_recall_curve,
    precision_score,
    recall_score,
    roc_auc_score,
)

DATA = Path("data/ml/datasets")
OUT = Path("data/ml/logs/sklearn_baseline_metrics.json")
MODEL_OUT = Path("data/ml_models/sklearn_tfidf_binary.pkl")


def load_split(name: str) -> tuple[list[str], list[int]]:
    with (DATA / f"{name}.csv").open(encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    texts = [row["text"] for row in rows]
    labels = [1 if row["binary_label"] == "1" else 0 for row in rows]
    return texts, labels


def summarize(y_true, scores, threshold: float) -> dict[str, float]:
    predicted = [1 if score >= threshold else 0 for score in scores]
    return {
        "threshold": threshold,
        "precision": round(precision_score(y_true, predicted, zero_division=0), 4),
        "recall": round(recall_score(y_true, predicted, zero_division=0), 4),
        "f1": round(f1_score(y_true, predicted, zero_division=0), 4),
        "accuracy": round(
            sum(1 for gold, pred in zip(y_true, predicted) if gold == pred) / len(y_true), 4
        ),
    }


def precision_at_recall(y_true, scores, target: float) -> float:
    precision, recall, _ = precision_recall_curve(y_true, scores)
    index = min(range(len(recall)), key=lambda i: abs(recall[i] - target))
    return round(float(precision[index]), 4)


def main() -> int:
    train_texts, train_labels = load_split("train")
    val_texts, val_labels = load_split("validation")
    test_texts, test_labels = load_split("test")

    vectorizer = TfidfVectorizer(
        analyzer="char", ngram_range=(1, 4), min_df=2,
        max_features=50000, sublinear_tf=True,
    )
    train_matrix = vectorizer.fit_transform(train_texts)
    classifier = LogisticRegression(
        class_weight="balanced", C=1.0, max_iter=1000, solver="liblinear",
    )
    classifier.fit(train_matrix, train_labels)

    report: dict[str, object] = {
        "method": "char 1-4gram TF-IDF(min_df=2, 50k) + LogisticRegression(balanced, C=1)",
        "feature_count": int(train_matrix.shape[1]),
        "splits": {},
    }

    for name, texts, labels in (
        ("validation", val_texts, val_labels),
        ("test", test_texts, test_labels),
    ):
        scores = classifier.predict_proba(vectorizer.transform(texts))[:, 1].tolist()
        report["splits"][name] = {
            "sample_count": len(labels),
            "positive_count": int(sum(labels)),
            "positive_rate": round(sum(labels) / len(labels), 4),
            "pr_auc": round(float(average_precision_score(labels, scores)), 4),
            "roc_auc": round(float(roc_auc_score(labels, scores)), 4),
            "precision_at_recall_0.3": precision_at_recall(labels, scores, 0.3),
            "precision_at_recall_0.5": precision_at_recall(labels, scores, 0.5),
            "operating_points": [summarize(labels, scores, t) for t in (0.5, 0.6, 0.7, 0.8)],
        }

    MODEL_OUT.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump({"vectorizer": vectorizer, "classifier": classifier}, MODEL_OUT)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    for name in ("validation", "test"):
        block = report["splits"][name]
        print(f"{name}: n={block['sample_count']} 正例率={block['positive_rate']} "
              f"PR-AUC={block['pr_auc']} ROC-AUC={block['roc_auc']} "
              f"R=0.3时P={block['precision_at_recall_0.3']}")
    print(f"指标 -> {OUT}")
    print(f"模型 -> {MODEL_OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())