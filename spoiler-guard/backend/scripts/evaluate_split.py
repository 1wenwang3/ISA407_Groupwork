"""在指定划分（test / validation）上评一个已训练 artifact。

训练器只负责训练与验证集挑选；测试集从不参与训练。本脚本把测试结果
单独算出来并打印，用于报告里的正式分数。

用法（backend 目录下）：
    PY="../../.venv-retrieval/bin/python"
    PYTHONPATH=. "$PY" scripts/evaluate_split.py \
        --artifact data/ml_models/_checkpoints/v1-csv-export/best-model.json \
        --bundle data/ml/bundles/test.bundle.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from app.ml.data.export import load_bundle
from app.ml.inference.predictor import SpoilerPredictor
from app.ml.models.artifact import ModelArtifact
from app.ml.training.metrics import classification_metrics


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", required=True)
    parser.add_argument("--bundle", required=True)
    parser.add_argument("--threshold", type=float, default=None,
                        help="按 spoiler 概率重新切阈值，默认用模型 argmax")
    parser.add_argument("--dump-errors", default="", help="输出误判样本 JSONL 路径")
    args = parser.parse_args()

    bundle = load_bundle(args.bundle)
    predictor = SpoilerPredictor(ModelArtifact.load(args.artifact))
    label_space = bundle.label_space

    y_true: list[int] = []
    y_pred: list[int] = []
    errors: list[dict[str, object]] = []
    spoiler_index = label_space.index("spoiler")

    for sample in bundle.samples:
        prediction = predictor.predict_one(sample.text)
        probabilities = prediction.probabilities or {}
        if args.threshold is None:
            # 评测时需要确定性标签：直接取 label_space 上的最大概率
            # （predict_one 在低置信度时会返回 uncertain，那不是数据集里的类别）
            predicted_label = max(
                label_space, key=lambda name: float(probabilities.get(name, 0.0))
            )
        else:
            score = float(probabilities.get("spoiler", 0.0))
            predicted_label = "spoiler" if score >= args.threshold else "non_spoiler"

        predicted_index = label_space.index(predicted_label)
        y_true.append(sample.label_index)
        y_pred.append(predicted_index)

        if predicted_index != sample.label_index:
            errors.append(
                {
                    "sample_id": sample.sample_id,
                    "episode_no": sample.episode_no,
                    "text": sample.text,
                    "gold": sample.label,
                    "pred": predicted_label,
                    "p_spoiler": round(float(probabilities.get("spoiler", 0.0)), 4),
                }
            )

    metrics = classification_metrics(y_true, y_pred, label_space)
    print(json.dumps(metrics, ensure_ascii=False, indent=2))

    if args.dump_errors:
        target = Path(args.dump_errors)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as handle:
            for row in errors:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(f"误判样本 {len(errors)} 条 -> {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())