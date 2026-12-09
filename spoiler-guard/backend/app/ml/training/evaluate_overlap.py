"""Evaluate exact training-text overlap with the saved binary MacBERT model."""
import argparse
import csv
import json
from itertools import groupby
from pathlib import Path

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

from app.ml.constants import BINARY_LABELS
from app.ml.training.metrics import classification_metrics


def summarize(rows):
    labels = [label for label, score in rows]
    metrics = classification_metrics(labels, [int(score > 0.5) for label, score in rows], BINARY_LABELS)
    positives = sum(labels)
    negatives = len(rows) - positives
    tp = fp = 0
    ap = area = 0.0
    # Aggregate equal scores before updating the precision-recall and ROC curves.
    for _, group in groupby(sorted(rows, key=lambda r: -r[1]), key=lambda r: r[1]):
        block = [label for label, score in group]
        pos = sum(block)
        neg = len(block) - pos
        area += neg * (tp + pos / 2)
        tp += pos
        fp += neg
        ap += pos * tp / (tp + fp)
    return dict(metrics, average_precision=ap / positives if positives else None,
                roc_auc=area / (positives * negatives) if positives and negatives else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("data", "run"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    args = parser.parse_args()
    with (args.data / "train.csv").open(encoding="utf-8-sig", newline="") as f:
        seen = {r["text"] for r in csv.DictReader(f)}
    with (args.data / "test.csv").open(encoding="utf-8-sig", newline="") as f:
        test = list(csv.DictReader(f))
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    tokenizer = AutoTokenizer.from_pretrained(args.run / "best", local_files_only=True)
    model = AutoModelForSequenceClassification.from_pretrained(args.run / "best", local_files_only=True).to(device).eval()
    groups = {"all": [], "seen": [], "unseen": []}
    with torch.inference_mode():
        for start in range(0, len(test), 32):
            batch = test[start:start + 32]
            inputs = tokenizer([r["text"] for r in batch], padding=True, truncation=True,
                               max_length=128, return_tensors="pt").to(device)
            scores = model(**inputs).logits.softmax(-1)[:, 1].tolist()
            for row, score in zip(batch, scores, strict=True):
                pair = (int(row["binary_label"]), score)
                groups["all"].append(pair)
                groups["seen" if row["text"] in seen else "unseen"].append(pair)
    result = {name: summarize(rows) for name, rows in groups.items() if rows}
    (args.run / "test_overlap.json").write_text(json.dumps(result, indent=2))
    for name, m in result.items():
        print(name, m["sample_count"], m["per_class"]["spoiler"], m["average_precision"], m["roc_auc"])


if __name__ == "__main__":
    main()
