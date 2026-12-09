"""实验三：验证集选融合权重，测试集报最终分数（防调参泄漏）。

实验二发现「进度感知零样本分数」和「不看进度分类器分数」互补，线性融合更好。
但融合权重不能在测试集上挑。本脚本：
  1. 在 validation（EP08）上扫权重 w，选 PR-AUC 最高的 w；
  2. 用这个 w 在 test（EP09-10）上报最终结果。

分数定义：
  progress_score = 弹幕 BGE 向量 与 阶段描述 的 top3 相似度中，
                   只保留「揭晓时间晚于弹幕自身位置」的那些阶段，取最大相似度；
                   若 top3 全是已揭晓内容，则该条为 0。
  classifier_score = B 线监督 TF-IDF 逻辑回归的剧透概率。
  融合 = w * classifier + (1 - w) * progress
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import numpy as np

BACKEND = Path(__file__).resolve().parents[1]
PROJECT = BACKEND.parents[1]
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from nlp_core.阶段判定 import load_stages, unlock_sec  # noqa: E402
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "expr2", Path(__file__).resolve().parent / "实验二_零样本进度感知.py")
_expr2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_expr2)

OUT = BACKEND / "data/ml/logs/expr3_fusion.json"


def load_split(name: str):
    with (BACKEND / f"data/ml/datasets/{name}.csv").open(encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    texts = [row["text"] for row in rows]
    labels = np.array([1 if row["binary_label"] == "1" else 0 for row in rows])
    viewer = np.array(
        [int(row["episode_no"]) * 100000 + int(row["video_time_ms"]) // 1000 for row in rows],
        dtype=np.int64,
    )
    return rows, texts, labels, viewer


def progress_scores(vectors, stage_vectors, stage_pos, viewer, top_k=3):
    sims = vectors @ stage_vectors.T
    top = np.argpartition(-sims, top_k, axis=1)[:, :top_k]
    picked = sims[np.arange(len(vectors))[:, None], top]
    ahead = (stage_pos[top] - viewer[:, None]) > 0
    return np.array(
        [row[mask].max() if mask.any() else 0.0 for row, mask in zip(picked, ahead)],
        dtype=np.float64,
    )


def main() -> int:
    import joblib
    from sklearn.metrics import average_precision_score, roc_auc_score

    stages = load_stages(PROJECT / "episode_events_stage.csv")
    stage_pos = np.array(
        [stage["episode"] * 100000 + unlock_sec(stage, stages) for stage in stages],
        dtype=np.int64,
    )
    tokenizer, session = _expr2.build_encoder()
    stage_vectors = _expr2.encode(tokenizer, session, [s["stage_label"] for s in stages])
    bundle = joblib.load(BACKEND / "data/ml_models/sklearn_tfidf_binary.pkl")
    vectorizer, classifier = bundle["vectorizer"], bundle["classifier"]

    data = {}
    for split in ("validation", "test"):
        rows, texts, labels, viewer = load_split(split)
        vectors = _expr2.encode(tokenizer, session, texts)
        data[split] = {
            "labels": labels,
            "progress": progress_scores(vectors, stage_vectors, stage_pos, viewer),
            "classifier": classifier.predict_proba(vectorizer.transform(texts))[:, 1],
        }
        print(f"{split}: {len(rows)} 条，正例 {int(labels.sum())}（{labels.mean():.2%}）")

    grid = [round(0.05 * step, 2) for step in range(1, 20)]
    sweep = []
    for weight in grid:
        value = average_precision_score(
            data["validation"]["labels"],
            weight * data["validation"]["classifier"]
            + (1 - weight) * data["validation"]["progress"],
        )
        sweep.append({"w_classifier": weight, "validation_pr_auc": round(float(value), 4)})
    best = max(sweep, key=lambda item: item["validation_pr_auc"])
    weight = best["w_classifier"]

    report = {
        "selection": {"split": "validation", "chosen_w_classifier": weight,
                      "validation_pr_auc": best["validation_pr_auc"], "sweep": sweep},
        "test": {},
    }
    test = data["test"]
    labels = test["labels"]
    variants = {
        "progress_aware_zero_shot": (test["progress"], "看进度，零样本，不训练"),
        "progress_blind_supervised": (test["classifier"], "不看进度，监督训练"),
        "fusion": (weight * test["classifier"] + (1 - weight) * test["progress"],
                   f"融合 w={weight}"),
        "fusion_equal": (0.5 * test["classifier"] + 0.5 * test["progress"], "融合 w=0.5 对照"),
    }
    for name, (scores, note) in variants.items():
        report["test"][name] = {
            "note": note,
            "pr_auc": round(float(average_precision_score(labels, scores)), 4),
            "roc_auc": round(float(roc_auc_score(labels, scores)), 4),
        }
    report["test"]["positive_rate_random"] = round(float(labels.mean()), 4)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n验证集选出的权重 w={weight}（val PR-AUC {best['validation_pr_auc']}）")
    print("测试集（EP09-10）结果：")
    for name, item in report["test"].items():
        if isinstance(item, dict):
            print(f"  {name:<28} PR-AUC {item['pr_auc']:.4f}  ROC-AUC {item['roc_auc']:.4f}"
                  f"  （{item['note']}）")
    print(f"  随机基准                     PR-AUC {report['test']['positive_rate_random']:.4f}")
    print(f"明细 -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())