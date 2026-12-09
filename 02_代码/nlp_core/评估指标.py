"""逐系统评估评论遮罩。JSONL 每行含 text、completed_episode、gold_spans、
hidden_spans，以及可选的 pair_id。字符区间为左闭右开，按 Python Unicode 码点计。
同一 pair_id 应恰有两个不同进度、同一原文的实例。"""
import argparse
import json
from collections import defaultdict


def positions(text, spans):
    covered = set()
    for span in spans:
        a, b = span["start"], span["end"]
        if type(a) is not int or type(b) is not int or not 0 <= a < b <= len(text):
            raise ValueError(f"无效字符区间 {a!r}, {b!r}")
        if "quote" in span and span["quote"] != text[a:b]:
            raise ValueError("quote 与原文不一致")
        covered.update(range(a, b))
    return covered


def ratio(n, d):
    return n / d if d else None


def evaluate(rows):
    hits = predicted = expected = total_chars = count = 0
    pairs = defaultdict(list)
    systems = set()
    for row in rows:
        text = row["text"]
        systems.add(row.get("system"))
        if len(systems) > 1:
            raise ValueError("每次只评估一个系统")
        progress = row["completed_episode"]
        if type(progress) is not int or progress < 0:
            raise ValueError("已看完集数须为非负整数")
        gold = positions(text, row["gold_spans"])
        pred = positions(text, row["hidden_spans"])
        hits += len(gold & pred)
        expected += len(gold)
        predicted += len(pred)
        total_chars += len(text)
        count += 1
        if row.get("pair_id") is not None:
            pairs[row["pair_id"]].append((text, progress, gold == pred))
    good_pairs = 0
    for key, pair in pairs.items():
        if len(pair) != 2 or pair[0][0] != pair[1][0] or pair[0][1] == pair[1][1]:
            raise ValueError(f"配对 {key!r} 需要原文相同、进度不同的两条实例")
        good_pairs += all(correct for _, _, correct in pair)
    safe = total_chars - expected
    return {"instances": count, "missed_chars": expected - hits,
            "wrongly_hidden_chars": predicted - hits,
            "precision": ratio(hits, predicted), "recall": ratio(hits, expected),
            "f1": ratio(2 * hits, expected + predicted),
            "safe_char_retention": ratio(safe - (predicted - hits), safe),
            "correct_pairs": good_pairs, "pairs": len(pairs),
            "pair_accuracy": ratio(good_pairs, len(pairs))}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jsonl", help="一个系统的人工标注与预测结果")
    args = parser.parse_args()
    with open(args.jsonl, encoding="utf-8-sig") as stream:
        print(json.dumps(evaluate(json.loads(s) for s in stream if s.strip()),
                         ensure_ascii=False, indent=2))
