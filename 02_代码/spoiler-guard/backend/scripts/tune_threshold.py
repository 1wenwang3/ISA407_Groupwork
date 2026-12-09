"""在验证集上扫阈值，挑出最优工作点，再用同一阈值评测试集。

为什么必须分两步：
  验证集（EP08）用来选阈值，测试集（EP09-10）只用来报最终分数。
  如果在测试集上挑阈值，报出来的分数就是作弊。

用法（backend 目录下）：
    PY="../../.venv-retrieval/bin/python"
    PYTHONPATH=. "$PY" scripts/tune_threshold.py \
        --artifact data/ml_models/_checkpoints/v2-min_df3/best-model.json \
        --val data/ml/bundles/validation.bundle.json \
        --test data/ml/bundles/test.bundle.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.ml.data.export import load_bundle
from app.ml.inference.predictor import SpoilerPredictor
from app.ml.models.artifact import ModelArtifact

GRID = [round(0.05 * step, 2) for step in range(1, 20)]


def scores(predictor: SpoilerPredictor, bundle) -> list[tuple[float, bool]]:
    rows = []
    for sample in bundle.samples:
        prediction = predictor.predict_one(sample.text)
        probability = float((prediction.probabilities or {}).get("spoiler", 0.0))
        rows.append((probability, sample.label == "spoiler"))
    return rows


def at_threshold(rows: list[tuple[float, bool]], threshold: float) -> dict[str, float]:
    tp = sum(1 for score, gold in rows if score >= threshold and gold)
    fp = sum(1 for score, gold in rows if score >= threshold and not gold)
    fn = sum(1 for score, gold in rows if score < threshold and gold)
    tn = len(rows) - tp - fp - fn
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    macro = (f1 + (2 * tn / (2 * tn + fn + fp) if (2 * tn + fn + fp) else 0.0)) / 2
    return {
        "threshold": threshold,
        "precision_spoiler": round(precision, 4),
        "recall_spoiler": round(recall, 4),
        "f1_spoiler": round(f1, 4),
        "macro_f1": round(macro, 4),
        "accuracy": round((tp + tn) / len(rows), 4),
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", required=True)
    parser.add_argument("--val", required=True)
    parser.add_argument("--test", required=True)
    parser.add_argument("--output", default="")
    args = parser.parse_args()

    predictor = SpoilerPredictor(ModelArtifact.load(args.artifact))
    val_rows = scores(predictor, load_bundle(args.val))
    test_rows = scores(predictor, load_bundle(args.test))

    table = [at_threshold(val_rows, t) for t in GRID]
    print("阈值  验证集 P / R / F1")
    for row in table:
        print(f"{row['threshold']:<5} {row['precision_spoiler']:<7} {row['recall_spoiler']:<7} {row['f1_spoiler']}")

    best = max(table, key=lambda row: (row["f1_spoiler"], row["threshold"]))
    print(f"\n验证集最优阈值 {best['threshold']}，F1 {best['f1_spoiler']}")

    final = at_threshold(test_rows, best["threshold"])
    print("测试集（用上面这个阈值）：")
    print(json.dumps(final, ensure_ascii=False, indent=2))

    if args.output:
        target = Path(args.output)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps({"val_sweep": table, "chosen": best, "test": final},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"已写入 {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())