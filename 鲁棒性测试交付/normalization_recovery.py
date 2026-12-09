"""归一化挽回实验：D-10 中表面类扰动的损失能否被一条规范化规则挽回。

背景（D-10 结论）：字符 n-gram 模型靠连续子串吃饭，字符间插符号使 PR-AUC 掉 26.9%，
逐字加空格掉 23.7%，全角化在噪声内波动。本实验验证工程推断——一条输入侧规范化规则
（NFKC 半角化 + 去空白 + 去分隔符）能把这部分损失挽回多少。

设计：
  1. 复用 robustness_test.py 的扰动函数与同一随机种子，扰动口径与 D-10 完全一致；
  2. 对可挽回的三种扰动（插符号 / 逐字空格 / 全角化），比较 扰动后 vs 扰动+归一化；
  3. 加两个对照：干净文本过归一化（确认规则不伤原始输入）、
     不可挽回扰动过归一化（删字 / 相邻互换，确认挽回不是"重打一次分"的假象）；
  4. 标签全程不变，模型不重训。

用法（在本目录下）：
    python normalization_recovery.py --data test.csv --model sklearn_tfidf_binary.pkl
"""
import argparse
import csv
import json
import random
import sys
import unicodedata
from pathlib import Path

import joblib

from robustness_test import (SEED, baseline, emoji_suffix, evaluate,
                             fullwidth, insert_punct, pinyin, space_split,
                             typo_drop, typo_swap)

HERE = Path(__file__).resolve().parent

# 分隔符集合：覆盖 D-10 插符号扰动用的 5 个字符及其全角形式，
# 外加常见同类符号。规则在实验前固定，不针对任何具体样本调整。
SEPARATORS = set("/·|＊*／｜＃#~～^_…")


def normalize(text):
    """NFKC 半角化 -> 去所有空白 -> 去分隔符。"""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(ch for ch in text if not ch.isspace())
    return "".join(ch for ch in text if ch not in SEPARATORS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default=str(HERE / "test.csv"))
    parser.add_argument("--model", default=str(HERE / "sklearn_tfidf_binary.pkl"))
    parser.add_argument("--out", default=str(HERE / "normalization_recovery_result.json"))
    args = parser.parse_args()

    rows = list(csv.DictReader(open(args.data, encoding="utf-8-sig")))
    texts = [r["text"] for r in rows]
    labels = [int(r["binary_label"]) for r in rows]
    print(f"样本 {len(labels)} 条，正例 {sum(labels)}（{sum(labels)/len(labels):.2%}）")

    model = joblib.load(args.model)
    vectorizer, classifier = model["vectorizer"], model["classifier"]

    arms = [
        ("无扰动（baseline）", baseline, False, "原始指标参照"),
        ("无扰动+归一化", baseline, True, "对照：规则不伤干净输入"),
        ("字符间插符号", insert_punct, False, "D-10 掉 26.9%"),
        ("字符间插符号+归一化", insert_punct, True, "可挽回"),
        ("逐字加空格", space_split, False, "D-10 掉 23.7%"),
        ("逐字加空格+归一化", space_split, True, "可挽回"),
        ("ASCII转全角", fullwidth, False, "D-10 噪声内波动"),
        ("ASCII转全角+归一化", fullwidth, True, "可挽回"),
        ("随机删字15%", typo_drop, False, "不可挽回（负对照）"),
        ("随机删字15%+归一化", typo_drop, True, "负对照：不应有明显回升"),
        ("相邻字互换", typo_swap, False, "不可挽回（负对照）"),
        ("相邻字互换+归一化", typo_swap, True, "负对照：不应有明显回升"),
        ("句尾加表情", emoji_suffix, False, "无害扰动参照"),
        ("整句转拼音", pinyin, False, "硬失效参照"),
    ]

    results = {}
    base_pr = None
    for name, fn, do_normalize, note in arms:
        rng = random.Random(SEED)
        try:
            if fn.__code__.co_argcount == 2:
                variants = [fn(t, rng) for t in texts]
            else:
                variants = [fn(t) for t in texts]
        except ImportError:
            print(f"跳过：{name}（缺依赖 pypinyin）")
            continue
        if do_normalize:
            variants = [normalize(t) for t in variants]
        metric = evaluate(variants, labels, vectorizer, classifier)
        metric["normalized"] = do_normalize
        metric["note"] = note
        if base_pr is None:
            base_pr = metric["pr_auc"]
        metric["pr_auc_recovered_vs_drop"] = round(
            (base_pr - metric["pr_auc"]) / base_pr, 4)
        results[name] = metric
        print(f"{name:<22} PR-AUC {metric['pr_auc']:.4f}  "
              f"ROC {metric['roc_auc']:.4f}  F1 {metric['f1_at_0.5']:.4f}  {note}")

    payload = {"data": args.data, "sample_count": len(labels),
               "positive_count": int(sum(labels)), "seed": SEED,
               "model": args.model,
               "normalization": "NFKC -> 去空白 -> 去分隔符 /·|＊*／｜＃#~～^_…",
               "results": results}
    with open(args.out, "w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
    print(f"\n已写入 {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
