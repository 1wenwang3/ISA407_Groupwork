"""系统二：BGE 检索后，用与系统一相同的进度提示词定位片段。"""
import argparse
import json

from .事件检索 import EventRetriever
from .进度条件判别 import classify_spans
from .局部遮罩 import render_mask


def analyze(text, completed_episode, candidates):
    events = [{k: event[k] for k in ("event_id", "event_description", "reveal_episode")}
              for event in candidates]
    spans = classify_spans(text, completed_episode, events)
    return {"system": "system2", "completed_episode": completed_episode,
            "candidates": candidates, **render_mask(text, spans)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text")
    parser.add_argument("--completed", nargs="+", type=int, required=True)
    parser.add_argument("--top-k", type=int, default=3)
    args = parser.parse_args()
    try:
        candidates = EventRetriever().search(args.text, args.top_k)
        for episode in args.completed:
            print(json.dumps(analyze(args.text, episode, candidates), ensure_ascii=False))
    except (ValueError, KeyError, OSError, TypeError, IndexError) as error:
        parser.exit(1, f"检测未完成：{error}\n")
