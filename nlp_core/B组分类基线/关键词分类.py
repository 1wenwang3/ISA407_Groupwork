"""B 组静态二分类基线。1 表示规则命中，0 表示未命中。"""
import argparse
import csv
import json
import re

from ..事件表读取 import PROJECT


# 第一版人工规则，正式评估前在开发集上确定并冻结。
OUTCOME_WORDS = (
    "猝死", "冻死", "溺死", "身亡", "遇害", "被杀", "被害", "杀害",
    "凶手是", "就是真凶", "就是凶手", "被捕", "自首", "被判刑", "定罪", "泄密",
)
CLAUSE_END = re.compile(r"[。！？!?；;，,\n]+")


def load_characters(path=PROJECT / "episode_events.csv"):
    names = set()
    with open(path, encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            for name in re.split(r"[、;；，/,]", row["characters"]):
                if name.strip():
                    names.add(name.strip())
    return sorted(names)


def classify(text, characters):
    if not text.strip():
        raise ValueError("请输入非空文本")
    matches = []
    for clause in CLAUSE_END.split(text):
        roles = [name for name in characters if name in clause]
        outcomes = [word for word in OUTCOME_WORDS if word in clause]
        if roles and outcomes:
            matches.append({"clause": clause, "characters": roles, "outcomes": outcomes})
    return {"system": "keyword_baseline", "prediction": int(bool(matches)), "matches": matches}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text", help="一条评论或弹幕的原文")
    args = parser.parse_args()
    print(json.dumps(classify(args.text, load_characters()), ensure_ascii=False, indent=2))
