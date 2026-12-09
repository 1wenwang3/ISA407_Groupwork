"""实验二：真实弹幕上的「进度感知」零样本检测 vs 「不看进度」监督分类器。

思路（关键点）：
  每条弹幕自带出现位置（第几集、第几秒），这就是「当前观众看到的进度」。
  用 BGE 把弹幕匹配到阶段表里的阶段，如果匹配到的阶段比观众当前进度还靠后，
  说明这条弹幕透露了观众还没看到的内容 —— 判为剧透。全程不用任何标注训练。

对照：
  B 线分类器是监督训练的，但它看不到进度；
  本方法是零样本的，却能看到进度。
  两者在同一个测试集（EP09-10 的真实人工标签）上比较 PR-AUC / ROC-AUC。

用法（backend 目录下）：
    PY="../../.venv-retrieval/bin/python"
    PYTHONPATH=. "$PY" scripts/实验二_零样本进度感知.py --limit 0
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import numpy as np

BACKEND = Path(__file__).resolve().parents[1]
PROJECT = BACKEND.parents[1]
sys.path.insert(0, str(PROJECT))

from nlp_core.阶段判定 import load_stages, unlock_sec  # noqa: E402

MODEL_DIR = PROJECT / ".models" / "bge-small-zh-v1.5"
QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："
OUT = BACKEND / "data/ml/logs/expr2_zero_shot.json"


def build_encoder():
    import onnxruntime as ort
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=512)
    tokenizer.enable_padding()
    session = ort.InferenceSession(
        str(MODEL_DIR / "model.onnx"), providers=["CPUExecutionProvider"]
    )
    return tokenizer, session


def encode(tokenizer, session, texts, batch_size=256):
    vectors = []
    fields = {"input_ids": "ids", "attention_mask": "attention_mask",
              "token_type_ids": "type_ids"}
    for start in range(0, len(texts), batch_size):
        chunk = [QUERY_PREFIX + text for text in texts[start:start + batch_size]]
        tokens = tokenizer.encode_batch(chunk)
        inputs = {
            item.name: np.asarray([getattr(t, fields[item.name]) for t in tokens], dtype=np.int64)
            for item in session.get_inputs()
        }
        hidden = session.run(["last_hidden_state"], inputs)[0]
        batch = np.ascontiguousarray(hidden[:, 0, :], dtype=np.float32)
        batch /= np.linalg.norm(batch, axis=1, keepdims=True) + 1e-12
        vectors.append(batch)
    return np.vstack(vectors)


def load_test(limit: int):
    with (BACKEND / "data/ml/datasets/test.csv").open(encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    if limit:
        rows = rows[:limit]
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0, help="0 表示全量")
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args()

    from sklearn.metrics import average_precision_score, roc_auc_score

    stages = load_stages(PROJECT / "episode_events_stage.csv")
    stage_texts = [stage["stage_label"] for stage in stages]
    stage_pos = np.array(
        [stage["episode"] * 100000 + unlock_sec(stage, stages) for stage in stages],
        dtype=np.int64,
    )

    tokenizer, session = build_encoder()
    stage_vectors = encode(tokenizer, session, stage_texts)

    rows = load_test(args.limit)
    texts = [row["text"] for row in rows]
    labels = [1 if row["binary_label"] == "1" else 0 for row in rows]
    viewer_pos = np.array(
        [int(row["episode_no"]) * 100000 + int(row["video_time_ms"]) // 1000 for row in rows],
        dtype=np.int64,
    )
    print(f"弹幕 {len(rows)} 条，阶段 {len(stages)} 个，开始编码…")

    vectors = encode(tokenizer, session, texts)
    scores = np.zeros(len(rows), dtype=np.float32)
    matched = []
    for start in range(0, len(rows), 512):
        block = vectors[start:start + 512]
        sims = block @ stage_vectors.T
        top = np.argpartition(-sims, args.top_k, axis=1)[:, :args.top_k]
        for offset, row_index in enumerate(range(start, start + len(block))):
            indexes = top[offset]
            row_sims = sims[offset, indexes]
            ahead = (stage_pos[indexes] - viewer_pos[row_index]) > 0
            value = float(row_sims[ahead].max()) if bool(ahead.any()) else 0.0
            scores[row_index] = value
            best = indexes[int(np.argmax(row_sims))]
            matched.append({
                "sample_id": rows[row_index]["sample_id"],
                "score": round(value, 4),
                "label": labels[row_index],
                "matched_stage": stages[int(best)]["stage_id"],
                "similarity": round(float(row_sims.max()), 4),
                "ahead": bool((stage_pos[int(best)] - viewer_pos[row_index]) > 0),
            })

    report = {
        "sample_count": len(rows),
        "positive_count": int(sum(labels)),
        "method": "BGE top3 阶段中是否存在超前阶段的最高相似度（零样本，无训练）",
        "pr_auc": round(float(average_precision_score(labels, scores)), 4),
        "roc_auc": round(float(roc_auc_score(labels, scores)), 4),
        "positive_rate": round(sum(labels) / len(labels), 4),
        "matched_ahead_rate": round(sum(1 for row in matched if row["ahead"]) / len(matched), 4),
        "matched_ahead_and_spoiler": round(
            sum(1 for row in matched if row["ahead"] and row["label"]) /
            max(1, sum(1 for row in matched if row["ahead"])), 4),
        "examples": [row for row in matched if row["ahead"] and row["label"]][:10],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"未看进度（B 线分类器）PR-AUC = 0.1867")
    print(f"看进度（零样本）      PR-AUC = {report['pr_auc']}  ROC-AUC = {report['roc_auc']}")
    print(f"随机基准（正例率）    PR-AUC = {report['positive_rate']}")
    print(f"判为超前的比例 {report['matched_ahead_rate']:.2%}，"
          f"其中确实是剧透 {report['matched_ahead_and_spoiler']:.2%}")
    print(f"明细 -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())