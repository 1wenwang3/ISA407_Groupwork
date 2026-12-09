"""按项目现有集号划分训练冻结 BERT 分类器，并在验证集上选择阈值。"""
import argparse
import csv
import json
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, f1_score, roc_auc_score
from sklearn.model_selection import train_test_split

from .中文BERT分类 import FrozenBert, metrics
from ..事件表读取 import PROJECT


def read_split(name, limit):
    with (PROJECT / "spoiler-guard" / "backend" / "data" / "ml" / "datasets" / f"{name}.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if limit and limit < len(rows):
        rows, _ = train_test_split(rows, train_size=limit, random_state=42,
                                   stratify=[row["binary_label"] for row in rows])
    return rows


def features(encoder, rows):
    texts = [row["text"] for row in rows]
    unique = list(dict.fromkeys(texts))
    index = {text: i for i, text in enumerate(unique)}
    vectors = []
    for start in range(0, len(unique), 256):
        batch = unique[start:start + 256]
        vectors.append(encoder.encode(batch))
        print(f"已编码 {start + len(batch)}/{len(unique)} 条不同原文", flush=True)
    return np.concatenate(vectors)[[index[t] for t in texts]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pilot", action="store_true", help="仅用训练和验证子集检查流程")
    pilot = parser.parse_args().pilot
    out = PROJECT.parent / "04_结果" / "冻结BERT完整运行" / ("流程验证" if pilot else "全量实验")
    out.mkdir(parents=True, exist_ok=True)
    encoder = FrozenBert()
    train = read_split("train", 256 if pilot else None)
    model = LogisticRegression(class_weight="balanced", C=1, solver="liblinear", max_iter=1000)
    model.fit(features(encoder, train), [int(row["binary_label"]) for row in train])
    report = {"training_rows": len(train), "pilot": pilot}
    for name in (["validation"] if pilot else ["validation", "test"]):
        rows = read_split(name, 256 if pilot else None)
        gold = [int(row["binary_label"]) for row in rows]
        scores = model.predict_proba(features(encoder, rows))[:, 1]
        if name == "validation":
            grid = [step / 20 for step in range(1, 20)]
            threshold = max(grid, key=lambda t: (round(f1_score(gold, scores >= t), 4), t))
        predictions = (scores >= threshold).astype(int)
        report[name] = dict(metrics(gold, predictions), rows=len(rows), positives=sum(gold),
                            threshold=threshold, pr_auc=average_precision_score(gold, scores),
                            roc_auc=roc_auc_score(gold, scores))
        with (out / f"{name}_predictions.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["sample_id", "gold", "score", "prediction"])
            writer.writerows(zip((row["sample_id"] for row in rows), gold, scores, predictions))
    (out / "metrics.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(out / "metrics.json")


if __name__ == "__main__":
    main()
