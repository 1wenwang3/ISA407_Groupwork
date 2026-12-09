"""实验一：进度感知规则 vs 不看进度的分类器（机制层面对照）。

做法：
  取阶段表的 161 个阶段描述当作待判文本，每个阶段自带「第几集第几秒揭晓」。
  对每个阶段构造两个观看进度：
      揭晓前 60 秒  ->  正确答案是「遮」
      揭晓后 60 秒  ->  正确答案是「放开」
  然后让两个系统分别作答：
      不看进度：B 线 TF-IDF 分类器，只回答「像不像剧透」，与进度无关
      看进度  ：系统三的秒级规则

  这个实验验证的是机制，不是泛化能力：输入就是阶段描述本身，
  所以系统三能 100% 命中是设计使然。真实弹幕的表现见实验二。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import joblib

BACKEND = Path(__file__).resolve().parents[1]
PROJECT = BACKEND.parents[1]
sys.path.insert(0, str(PROJECT))

from nlp_core.阶段判定 import load_stages, should_mask, unlock_sec  # noqa: E402

MODEL = BACKEND / "data/ml_models/sklearn_tfidf_binary.pkl"
OUT = BACKEND / "data/ml/logs/expr1_mechanism.json"


def main() -> int:
    stages = load_stages(PROJECT / "episode_events_stage.csv")
    bundle = joblib.load(MODEL)
    vectorizer, classifier = bundle["vectorizer"], bundle["classifier"]

    texts = [stage["stage_label"] for stage in stages]
    scores = classifier.predict_proba(vectorizer.transform(texts))[:, 1].tolist()

    rule_hits = classifier_hits = 0
    rows = []
    for stage, score in zip(stages, scores):
        reveal = unlock_sec(stage, stages)
        before = (stage["episode"], max(0, reveal - 60))
        after = (stage["episode"], reveal + 60)

        rule_before = should_mask(stage["episode"], reveal, *before)
        rule_after = should_mask(stage["episode"], reveal, *after)
        clf_before = score >= 0.5
        clf_after = score >= 0.5          # 分类器看到的输入完全一样
        rule_hits += int(rule_before is True) + int(rule_after is False)
        classifier_hits += int(clf_before is True) + int(clf_after is False)
        rows.append({
            "stage_id": stage["stage_id"],
            "episode": stage["episode"],
            "reveal_sec": reveal,
            "rule": [rule_before, rule_after],
            "classifier": [clf_before, clf_after],
            "score": round(score, 4),
        })

    total = len(stages) * 2
    report = {
        "stage_count": len(stages),
        "decision_points": total,
        "progress_aware_accuracy": round(rule_hits / total, 4),
        "progress_blind_accuracy": round(classifier_hits / total, 4),
        "classifier_positive_rate": round(
            sum(1 for row in rows if row["classifier"][0]) / len(rows), 4
        ),
        "progress_discrimination": {
            "progress_aware": round(
                sum(1 for row in rows if row["rule"][0] != row["rule"][1]) / len(rows), 4
            ),
            "progress_blind": round(
                sum(1 for row in rows
                    if row["classifier"][0] != row["classifier"][1]) / len(rows), 4
            ),
        },
        "rows": rows,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"阶段 {report['stage_count']} 个，判定点 {total} 个")
    print(f"看进度（系统三）  正确率 {report['progress_aware_accuracy']:.2%}")
    print(f"不看进度（分类器）正确率 {report['progress_blind_accuracy']:.2%}")
    print(f"分类器把阶段描述判成剧透的比例 {report['classifier_positive_rate']:.2%}")
    print(f"同一文本在不同进度下给出不同判定的比例："
          f"看进度 {report['progress_discrimination']['progress_aware']:.2%} / "
          f"不看进度 {report['progress_discrimination']['progress_blind']:.2%}")
    print(f"明细 -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())