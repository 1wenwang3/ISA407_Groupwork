"""D-10 鲁棒性测试：对测试集做保标签扰动，观察指标下降幅度。

用法（在解压目录内）：
    python robustness_test.py --data test.csv --model sklearn_tfidf_binary.pkl

可选：
    --sample 2000        只跑前 N 条（调通流程用）
    --out result.json    输出文件名
    --with-pinyin        额外跑拼音扰动（需要 pip install pypinyin）

输入 CSV 需含 text 和 binary_label 两列（本项目的 test.csv 即满足）。
label 全程不变，只改文本表面形式。
"""
import argparse
import csv
import json
import random
import sys

import joblib
from sklearn.metrics import (average_precision_score, f1_score,
                             precision_recall_fscore_support, roc_auc_score)

SEED = 20261210


# ---------- 扰动函数：输入原文，输出变体 ----------
def baseline(text):
    return text


def insert_punct(text, rng):
    """字符间随机插入分隔符，模拟“凶/手/是/他”这种躲避检测的写法。"""
    marks = "/·|＊*"
    out = []
    for ch in text:
        out.append(ch)
        if rng.random() < 0.35:
            out.append(rng.choice(marks))
    return "".join(out)


def space_split(text):
    """每两个字之间插一个空格。"""
    return " ".join(text)


def fullwidth(text):
    """ASCII 字符转全角，模拟输入法差异。"""
    out = []
    for ch in text:
        code = ord(ch)
        if 0x21 <= code <= 0x7E:
            out.append(chr(code + 0xFEE0))
        else:
            out.append(ch)
    return "".join(out)


def emoji_suffix(text):
    """句尾加表情。"""
    return text + "😭" if len(text) % 2 == 0 else text + "🤔"


def typo_drop(text, rng):
    """随机删掉 15% 的字符，模拟错字与手快漏字。"""
    if len(text) <= 2:
        return text
    keep = [ch for ch in text if rng.random() > 0.15]
    return "".join(keep) or text


def typo_swap(text, rng):
    """随机交换相邻两个字，模拟手误。"""
    chars = list(text)
    for i in range(len(chars) - 1):
        if rng.random() < 0.15:
            chars[i], chars[i + 1] = chars[i + 1], chars[i]
    return "".join(chars)


def pinyin(text):
    """整句转无声调拼音，模拟“xiongshoujiushita”这种写法。"""
    from pypinyin import lazy_pinyin
    return "".join(lazy_pinyin(text))


PERTURBATIONS = [
    ("无扰动（baseline）", baseline, False),
    ("字符间插符号", insert_punct, False),
    ("逐字加空格", space_split, False),
    ("ASCII转全角", fullwidth, False),
    ("句尾加表情", emoji_suffix, False),
    ("随机删字15%", typo_drop, False),
    ("相邻字互换", typo_swap, False),
    ("整句转拼音", pinyin, True),
]


# ---------- 评估 ----------
def evaluate(texts, labels, vectorizer, classifier):
    matrix = vectorizer.transform(texts)
    scores = classifier.predict_proba(matrix)[:, 1]
    preds = (scores >= 0.5).astype(int)
    precision, recall, f1_binary, _ = precision_recall_fscore_support(
        labels, preds, average="binary", zero_division=0)
    return {
        "sample_count": len(labels),
        "pr_auc": round(average_precision_score(labels, scores), 4),
        "roc_auc": round(roc_auc_score(labels, scores), 4),
        "f1_at_0.5": round(f1_score(labels, preds, zero_division=0), 4),
        "precision_at_0.5": round(precision, 4),
        "recall_at_0.5": round(recall, 4),
        "predicted_positive_rate": round(float(sum(preds)) / len(preds), 4),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default="test.csv", help="测试集 CSV，需含 text 与 binary_label")
    parser.add_argument("--model", default="sklearn_tfidf_binary.pkl", help="joblib 保存的模型")
    parser.add_argument("--sample", type=int, default=0, help="只取前 N 条，0 表示全量")
    parser.add_argument("--out", default="robustness_result.json", help="结果文件名")
    parser.add_argument("--with-pinyin", action="store_true", help="额外跑拼音扰动")
    args = parser.parse_args()

    rows = list(csv.DictReader(open(args.data, encoding="utf-8-sig")))
    if args.sample:
        rows = rows[: args.sample]
    texts = [r["text"] for r in rows]
    labels = [int(r["binary_label"]) for r in rows]
    print(f"样本 {len(labels)} 条，正例 {sum(labels)}（{sum(labels)/len(labels):.2%}）")

    model = joblib.load(args.model)
    vectorizer, classifier = model["vectorizer"], model["classifier"]

    results, base_pr = {}, None
    for name, fn, needs_dep in PERTURBATIONS:
        if needs_dep and not args.with_pinyin:
            print(f"跳过：{name}（需 --with-pinyin）")
            continue
        rng = random.Random(SEED)
        try:
            if fn.__code__.co_argcount == 2:
                variants = [fn(t, rng) for t in texts]
            else:
                variants = [fn(t) for t in texts]
        except ImportError:
            print(f"跳过：{name}（缺依赖 pypinyin）")
            continue
        metric = evaluate(variants, labels, vectorizer, classifier)
        if base_pr is None:
            base_pr = metric["pr_auc"]
            metric["pr_auc_drop"] = 0.0
        else:
            metric["pr_auc_drop"] = round(base_pr - metric["pr_auc"], 4)
        results[name] = metric
        print(f"{name:<18} PR-AUC {metric['pr_auc']:.4f}  "
              f"ROC {metric['roc_auc']:.4f}  F1 {metric['f1_at_0.5']:.4f}  "
              f"ΔPR {metric['pr_auc_drop']:+.4f}")

    payload = {"data": args.data, "sample_count": len(labels),
               "positive_count": int(sum(labels)), "seed": SEED,
               "model": args.model, "results": results}
    with open(args.out, "w", encoding="utf-8") as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=2)
    print(f"\n已写入 {args.out}")


if __name__ == "__main__":
    sys.exit(main())